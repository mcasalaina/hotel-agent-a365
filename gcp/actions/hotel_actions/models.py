"""Typed request contracts for the four hotel write actions.

Ported from fabric/notebooks/contracts.json and the HotelReservationAction,
HotelRestaurantAction, HotelBillingDisputeAction, and HotelServiceRequestAction notebooks.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

RESERVATION_WINDOW = (date(2026, 5, 8), date(2027, 6, 7))
ActionType = Literal["reservation", "restaurant_reservation", "billing_dispute", "service_request"]

EntityId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
PropertyId = Annotated[str, Field(pattern=r"^HTL-0(0[1-9]|1[0-9]|20)$")]
ShortText = Annotated[str, Field(min_length=1, max_length=64)]


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must include a UTC offset")
    return value.astimezone(UTC)


UtcDateTime = Annotated[datetime, AfterValidator(_aware)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReservationPayload(_Strict):
    reservation_id: EntityId
    guest_id: EntityId
    property_id: PropertyId
    room_type_id: EntityId
    check_in: date
    check_out: date
    room_count: int = Field(ge=1, le=20)
    rate_total: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    status: Literal["future", "arriving", "in_house"] = "future"
    channel: Literal["direct", "ota", "corporate", "wholesale"]
    cancellation_policy: Literal["flexible", "nonrefundable"]

    @model_validator(mode="after")
    def _dates(self) -> ReservationPayload:
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        low, high = RESERVATION_WINDOW
        if self.check_in < low or self.check_out > high:
            raise ValueError("Reservation dates are outside the supported range.")
        return self


class RestaurantPayload(_Strict):
    restaurant_reservation_id: EntityId
    guest_id: EntityId
    property_id: PropertyId
    outlet_id: EntityId
    reservation_at: UtcDateTime
    party_size: int = Field(ge=1, le=50)
    status: Literal["confirmed", "seated", "cancelled"]


class BillingDisputePayload(_Strict):
    billing_dispute_id: EntityId
    folio_id: EntityId
    dispute_type: Literal[
        "minibar", "tax_or_fee", "cancellation_fee", "room_rate", "duplicate_charge", "parking",
        "service_charge",
    ]
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    status: Literal["open", "under_review", "resolved"] | None = None
    opened_at: UtcDateTime | None = None


class SpecialRequestPayload(_Strict):
    scope: Literal["special_request"]
    entity_id: EntityId
    property_id: PropertyId
    status: Literal["requested", "confirmed", "fulfilled"]
    reservation_id: EntityId
    guest_id: EntityId
    request_type: ShortText
    requested_at: UtcDateTime
    details: Annotated[str, Field(min_length=1, max_length=2000)]
    create_operations_follow_up: bool = False


class MaintenanceRequestPayload(_Strict):
    scope: Literal["maintenance_request"]
    entity_id: EntityId
    property_id: PropertyId
    status: Literal["open", "in_progress", "resolved"]
    stay_id: EntityId
    room_id: EntityId
    request_type: ShortText
    reported_at: UtcDateTime
    priority: Literal["low", "normal", "high", "emergency"]
    work_order_id: EntityId | None = None
    work_order_status: Literal["assigned", "in_progress", "completed"] | None = None


class _Envelope(_Strict):
    idempotency_key: UUID
    confirmation_id: UUID
    expected_record_version: int | None = Field(default=None, ge=0)
    request_timestamp_utc: UtcDateTime
    correlation_id: Annotated[str, Field(max_length=128)] | None = None

    action_type: str = ""

    def payload_dict(self) -> dict[str, object]:
        return self.payload.model_dump(mode="json")  # type: ignore[attr-defined]

    def request_hash(self) -> str:
        """Stable hash of the business request (not timestamps), used for idempotency."""
        body = {
            "action_type": self.action_type,
            "action": self.action,  # type: ignore[attr-defined]
            "payload": self.payload_dict(),
            "expected_record_version": self.expected_record_version,
        }
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    @property
    def target_id(self) -> str:
        raise NotImplementedError

    @property
    def guest_id(self) -> str | None:
        return getattr(self.payload, "guest_id", None)  # type: ignore[attr-defined]


class ReservationRequest(_Envelope):
    action_type: Literal["reservation"] = "reservation"
    action: Literal["create", "change", "cancel"]
    payload: ReservationPayload

    @property
    def target_id(self) -> str:
        return self.payload.reservation_id


class RestaurantRequest(_Envelope):
    action_type: Literal["restaurant_reservation"] = "restaurant_reservation"
    action: Literal["create", "change", "cancel"]
    payload: RestaurantPayload

    @property
    def target_id(self) -> str:
        return self.payload.restaurant_reservation_id


class BillingDisputeRequest(_Envelope):
    action_type: Literal["billing_dispute"] = "billing_dispute"
    action: Literal["open", "update", "resolve"]
    payload: BillingDisputePayload
    expected_record_version: int = Field(ge=0)

    @property
    def target_id(self) -> str:
        return self.payload.billing_dispute_id


class ServiceRequestRequest(_Envelope):
    action_type: Literal["service_request"] = "service_request"
    action: Literal["create", "update", "resolve"]
    payload: Annotated[
        SpecialRequestPayload | MaintenanceRequestPayload, Field(discriminator="scope")
    ]

    @property
    def target_id(self) -> str:
        return self.payload.entity_id


ActionRequest = ReservationRequest | RestaurantRequest | BillingDisputeRequest | ServiceRequestRequest
REQUEST_MODELS: dict[str, type[_Envelope]] = {
    "reservation": ReservationRequest,
    "restaurant_reservation": RestaurantRequest,
    "billing_dispute": BillingDisputeRequest,
    "service_request": ServiceRequestRequest,
}


class ActionResult(BaseModel):
    status: Literal["committed", "pending_reconciliation", "idempotent_replay", "queued"]
    action_type: str
    action: str
    target_id: str
    confirmation_id: str
    idempotency_key: str
    record_version: int | None = None
    verified: bool = False
    attempts: int = 0
    extra: dict[str, object] = Field(default_factory=dict)
