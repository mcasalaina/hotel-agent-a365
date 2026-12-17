"""Identity/authorization context and pre-tool guards.

The Teams relay (gcp/teams_relay) creates each Agent Engine session with the federated
end user's identity in session state. Authorization claims (scopes, authorized guest IDs)
are read from the same state and can only be set by the trusted caller that creates the
session; the model cannot write them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Keys written by gcp/teams_relay/hotel_teams_relay/identity.py
STATE_USER_OID = "user_oid"
STATE_USER_UPN = "user_upn"
STATE_TENANT_ID = "tenant_id"
STATE_CHANNEL = "channel"
# Authorization claims supplied by the relay when writes are enabled.
STATE_SCOPES = "hotel_scopes"
STATE_AUTHORIZED_GUEST_IDS = "hotel_authorized_guest_ids"
STATE_PENDING_ACTIONS = "hotel_pending_actions"

STAFF_SCOPE = "hotel.staff"
WRITE_TOOL_ACTION_TYPES = {
    "prepare_reservation_action": "reservation",
    "prepare_restaurant_action": "restaurant_reservation",
    "prepare_billing_dispute_action": "billing_dispute",
    "prepare_service_request_action": "service_request",
}
WRITE_TOOL_NAMES = frozenset({*WRITE_TOOL_ACTION_TYPES, "confirm_hotel_action"})

GUEST_RECORD_TOPIC_PATTERN = re.compile(
    r"\b(reservations?|bookings?|booked|arrivals?|arriving|check[- ]?ins?|staying|stays?|"
    r"room numbers?|folios?)\b",
    re.IGNORECASE,
)
GUEST_REFERENCE_PATTERN = re.compile(
    r"(?i:\b(?:guest|guest_id|named)\b)|"
    r"\b(?i:for|of|by|about|whether|is|has|have|does|do|did)\s+(?!Hotel\b)[A-Z][a-z]+\s+[A-Z][a-z]+\b"
)
GUEST_LOOKUP_REFUSAL = (
    "Not queried: guest-specific reservation and room records are unavailable in this channel "
    "because the requester's identity and authority are not verified. Do not confirm or deny "
    "whether any named person has a reservation, a stay, or a room. Tell the user you can't "
    "share or confirm another guest's details, and that the guest can contact the hotel directly."
)
WRITES_DISABLED_REFUSAL = (
    "Not performed: this deployment is read-only. Do not claim that any reservation, dining "
    "booking, billing dispute, or service request was created, changed, or cancelled."
)


def is_guest_record_lookup(question: str) -> bool:
    return bool(GUEST_RECORD_TOPIC_PATTERN.search(question) and GUEST_REFERENCE_PATTERN.search(question))


def _as_set(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        return frozenset(v for v in value.replace(",", " ").split() if v)
    return frozenset(str(v) for v in value)


@dataclass(frozen=True)
class CallerIdentity:
    user_oid: str
    user_upn: str
    tenant_id: str
    scopes: frozenset[str]
    authorized_guest_ids: frozenset[str]

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> CallerIdentity:
        return cls(
            user_oid=str(state.get(STATE_USER_OID) or ""),
            user_upn=str(state.get(STATE_USER_UPN) or "").lower(),
            tenant_id=str(state.get(STATE_TENANT_ID) or "").lower(),
            scopes=_as_set(state.get(STATE_SCOPES)),
            authorized_guest_ids=_as_set(state.get(STATE_AUTHORIZED_GUEST_IDS)),
        )

    def is_verified(self, expected_tenant: str) -> bool:
        return bool(self.user_upn and expected_tenant and self.tenant_id == expected_tenant.lower())

    def is_staff(self, expected_tenant: str) -> bool:
        return self.is_verified(expected_tenant) and STAFF_SCOPE in self.scopes

    def write_denial(self, action_type: str | None, expected_tenant: str) -> str | None:
        if not self.is_verified(expected_tenant):
            return "Not performed: the requester's identity is not verified for hotel changes."
        if action_type and f"hotel.{action_type}.write" not in self.scopes:
            return "Not performed: the requester is not authorized for this kind of hotel change."
        return None

    def headers(self) -> dict[str, str]:
        return {
            "X-Hotel-User-Upn": self.user_upn,
            "X-Hotel-Tenant-Id": self.tenant_id,
            "X-Hotel-User-Scopes": " ".join(sorted(self.scopes)),
            "X-Hotel-Authorized-Guest-Ids": " ".join(sorted(self.authorized_guest_ids)),
        }


def make_before_tool_guard(*, read_only: bool, writes_enabled: bool, expected_tenant: str):
    """Returns an ADK before_tool_callback. Returning a dict skips the tool call entirely."""

    def guard(tool: Any, args: dict[str, Any], tool_context: Any) -> dict[str, Any] | None:
        name = getattr(tool, "name", "")
        identity = CallerIdentity.from_state(tool_context.state)
        if name == "query_hotel_operations_data":
            question = str(args.get("question", ""))
            restricted = read_only or not identity.is_staff(expected_tenant)
            if restricted and is_guest_record_lookup(question):
                return {"result": GUEST_LOOKUP_REFUSAL}
            return None
        if name in WRITE_TOOL_NAMES:
            if read_only or not writes_enabled:
                return {"result": WRITES_DISABLED_REFUSAL}
            denial = identity.write_denial(WRITE_TOOL_ACTION_TYPES.get(name), expected_tenant)
            if denial:
                return {"result": denial}
            return None
        return None

    return guard
