"""ADK function tools for the hotel guest agent.

Read tools are always registered. Write tools are registered only when writes are enabled
and the deployment is not read-only; they also re-check authorization at call time.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from hotel_guest_agent.actions_client import ActionsClient
from hotel_guest_agent.data_agent_client import DataAgentClient
from hotel_guest_agent.guards import (
    GUEST_LOOKUP_REFUSAL,
    STATE_PENDING_ACTIONS,
    WRITES_DISABLED_REFUSAL,
    CallerIdentity,
    is_guest_record_lookup,
)
from hotel_knowledge.search import KnowledgeSearch

PROPERTY_CONTEXT_DIRECTIVE = (
    " Always include the exact internal property_id with the official property name in this tool "
    "response. The identifier is required for tool coordination but must not be recommended for "
    "display to the user. For a named guest reservation lookup, first resolve the exact guest_id "
    "from the guest's first and last name, then join reservations on that guest_id. A request for "
    "'any reservations' or reservations 'on file' means all dates and statuses, including "
    "completed and cancelled; only filter to active or upcoming reservations when the question "
    "explicitly asks for that filter. For a guest lookup, always return the exact guest_id. For a "
    "hotel and room lookup, always return the exact property_id and room_type_id needed by the "
    "write tool, and limit the result to the requested hotel. "
    "For a chain-wide aggregation, query the complete property roster, return an overall total and "
    "a Markdown table with exactly 20 rows using property name and count only, and include "
    "properties with zero matching records. Never collapse zero-count rows into an 'all other "
    "properties' summary. For a "
    "forward-looking reservation window, interpret reservations as arrivals by check_in with "
    "status future or arriving unless the user explicitly asks for records created or booked "
    "during the window. Return the exact date range without narrating this interpretation. For an "
    "exact reservation, "
    "folio, dispute, request, or work-order identifier, search the full record history and do not "
    "apply a date window unless the user explicitly requests one."
)
RELATIVE_DATE_PATTERN = re.compile(
    r"\b(today|tomorrow|yesterday|next week|this week|last week|next \d+ days?|upcoming)\b",
    re.IGNORECASE,
)
CHAIN_WIDE_PATTERN = re.compile(
    r"\b(chain[- ]wide|all (?:hotel )?(?:hotels|properties)|"
    r"every (?:hotel )?(?:hotel|property)|each (?:hotel )?(?:hotel|property))\b",
    re.IGNORECASE,
)
RESERVATION_TOPIC_PATTERN = re.compile(
    r"\b(reservations?|bookings?|booked|arrivals?|arriving|check[- ]?ins?)\b",
    re.IGNORECASE,
)
ACTION_NAMESPACE = uuid.UUID("5d0f3f0e-8f8e-4f5c-9a51-6c7a2b1e0d42")


def tool_error(exc: Exception) -> str:
    return f"Error: {type(exc).__name__}: {exc}"


def authoritative_date_directive(question: str, today: date) -> str:
    if not RELATIVE_DATE_PATTERN.search(question):
        return ""
    return (
        " Today's authoritative UTC date is "
        f"{today.isoformat()}, and a relative next-7-days window ends "
        f"{(today + timedelta(days=6)).isoformat()}, inclusive."
    )


def governed_question(question: str, today: date) -> str:
    return f"{question.strip()}{PROPERTY_CONTEXT_DIRECTIVE}{authoritative_date_directive(question, today)}"


class HotelTools:
    def __init__(
        self,
        *,
        knowledge: KnowledgeSearch,
        data_agent: DataAgentClient,
        today: Callable[[], date],
        read_only: bool,
        writes_enabled: bool,
        expected_tenant: str,
        actions: ActionsClient | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.knowledge = knowledge
        self.data_agent = data_agent
        self.today = today
        self.read_only = read_only
        self.writes_enabled = writes_enabled and not read_only
        self.expected_tenant = expected_tenant
        self.actions = actions
        self.clock = clock

    # ---- read tools -------------------------------------------------------------------
    def read_tools(self) -> list[Callable[..., Any]]:
        knowledge, data = self.knowledge, self.data_agent
        today, restricted_mode = self.today, self.read_only
        expected_tenant = self.expected_tenant

        def search_hotel_knowledge(question: str, property_id: str = "", as_of: str = "") -> str:
            """Search approved hotel knowledge (property profiles, FAQs, dining, guest policies,
            dated notices). Property and effective-date filters are enforced on every search.

            Args:
                question: The guest's question. Include the full official hotel name for any
                    property-specific question. For a reservation's property, include the exact
                    marker 'Confirmed from hotel data: HTL-###' from a prior data result.
                property_id: Optional internal property ID (HTL-001..HTL-020) when known.
                as_of: Optional effective date (YYYY-MM-DD); defaults to today's business date.

            Returns:
                JSON with result snippets, citations (references), and the applied filter.
            """
            try:
                return knowledge.search_json(question, property_id or None, as_of or today().isoformat())
            except Exception as exc:  # surfaced to the model as a tool error string
                return tool_error(exc)

        async def query_hotel_operations_data(question: str, tool_context: Any = None) -> str:
            """Query governed hotel operations and guest-services data (reservations, stays,
            restaurant reservations, folios, disputes, requests, rooms, rates, maintenance,
            metrics). Resolve hotels to official names and return complete chain-wide
            breakdowns when requested. Internal identifiers are for tool coordination only.

            Args:
                question: A focused natural-language data question.

            Returns:
                The data agent's answer and result rows.
            """
            if not question.strip():
                return tool_error(ValueError("question must not be empty"))
            state = getattr(tool_context, "state", None) or {}
            identity = CallerIdentity.from_state(state)
            if (restricted_mode or not identity.is_staff(expected_tenant)) and is_guest_record_lookup(question):
                return GUEST_LOOKUP_REFUSAL
            current = today()
            try:
                if CHAIN_WIDE_PATTERN.search(question) and RESERVATION_TOPIC_PATTERN.search(question):
                    fact_question = (
                        f"{question.strip()} Use guest-services reservation facts only. Do not query "
                        "the property roster. For an active forward-looking reservation window, filter "
                        "check_in to the requested inclusive date range and status to future or "
                        "arriving. Group by property_id and return property_id and count for every "
                        f"nonzero group.{authoritative_date_directive(question, current)}"
                    )
                    roster_question = (
                        "Use the operations properties table only. Return the complete hotel roster "
                        "as exactly 20 property_id and official property name pairs. Do not query "
                        "reservations."
                    )
                    fact_answer, roster_answer = await asyncio.gather(
                        asyncio.to_thread(data.ask, fact_question),
                        asyncio.to_thread(data.ask, roster_question),
                    )
                    return (
                        "Reservation counts by internal property key:\n"
                        f"{fact_answer}\n\nOfficial hotel roster:\n{roster_answer}\n\n"
                        "Join the two results by property_id. In the final answer, show every "
                        "official hotel name and its count, use zero for missing count groups, and "
                        "do not show IDs."
                    )
                return await asyncio.to_thread(data.ask, governed_question(question, current))
            except Exception as exc:
                return tool_error(exc)

        return [search_hotel_knowledge, query_hotel_operations_data]

    # ---- write tools ------------------------------------------------------------------
    def write_tools(self) -> list[Callable[..., Any]]:
        if not self.writes_enabled or self.actions is None:
            return []
        prepare = self._prepare

        def prepare_reservation_action(
            action: str, request_reference: str, payload_json: str, tool_context: Any,
            expected_record_version: int | None = None,
        ) -> str:
            """Prepare (do not perform) a hotel room reservation create, change, or cancel.

            Args:
                action: create, change, or cancel.
                request_reference: Stable reference for this request (reuse it on retries).
                payload_json: JSON with reservation_id, guest_id, property_id, room_type_id,
                    check_in, check_out, room_count, rate_total, currency, channel,
                    cancellation_policy, and optional status.
                expected_record_version: Current record_version for change or cancel.

            Returns:
                A summary to read back to the user; nothing changes until confirm_hotel_action.
            """
            return prepare("reservation", action, request_reference, payload_json, expected_record_version, tool_context)

        def prepare_restaurant_action(
            action: str, request_reference: str, payload_json: str, tool_context: Any,
            expected_record_version: int | None = None,
        ) -> str:
            """Prepare (do not perform) a restaurant reservation create, change, or cancel.

            Args:
                action: create, change, or cancel.
                request_reference: Stable reference for this request.
                payload_json: JSON with restaurant_reservation_id, guest_id, property_id,
                    outlet_id, reservation_at (ISO 8601 with offset), party_size, status.
                expected_record_version: Current record_version for change or cancel.
            """
            return prepare("restaurant_reservation", action, request_reference, payload_json, expected_record_version, tool_context)

        def prepare_billing_dispute_action(
            action: str, request_reference: str, payload_json: str, expected_record_version: int, tool_context: Any,
        ) -> str:
            """Prepare (do not perform) opening, updating, or resolving a folio billing dispute.

            Args:
                action: open, update, or resolve.
                request_reference: Stable reference for this request.
                payload_json: JSON with billing_dispute_id, folio_id, dispute_type, amount,
                    optional status and opened_at.
                expected_record_version: Current record_version (0 when opening).
            """
            return prepare("billing_dispute", action, request_reference, payload_json, expected_record_version, tool_context)

        def prepare_service_request_action(
            action: str, request_reference: str, payload_json: str, tool_context: Any,
            expected_record_version: int | None = None,
        ) -> str:
            """Prepare (do not perform) a guest special request or a maintenance request.

            Args:
                action: create, update, or resolve.
                request_reference: Stable reference for this request.
                payload_json: JSON with scope (special_request or maintenance_request), entity_id,
                    property_id, status, and the scope-specific fields.
                expected_record_version: Current record_version for update or resolve.
            """
            return prepare("service_request", action, request_reference, payload_json, expected_record_version, tool_context)

        def confirm_hotel_action(request_reference: str, tool_context: Any) -> str:
            """Perform a previously prepared hotel change after the user explicitly confirmed it
            in a later message. Never call this in the same turn as the prepare call.

            Args:
                request_reference: The reference used when preparing the action.

            Returns:
                The verified, persisted result of the change.
            """
            return self._confirm(request_reference, tool_context)

        return [
            prepare_reservation_action,
            prepare_restaurant_action,
            prepare_billing_dispute_action,
            prepare_service_request_action,
            confirm_hotel_action,
        ]

    def _authorized(self, tool_context: Any, action_type: str | None) -> tuple[CallerIdentity | None, str | None]:
        if not self.writes_enabled:
            return None, WRITES_DISABLED_REFUSAL
        identity = CallerIdentity.from_state(tool_context.state)
        denial = identity.write_denial(action_type, self.expected_tenant)
        return (None, denial) if denial else (identity, None)

    def _prepare(
        self, action_type: str, action: str, reference: str, payload_json: str,
        expected_record_version: int | None, tool_context: Any,
    ) -> str:
        identity, denial = self._authorized(tool_context, action_type)
        if denial or identity is None:
            return denial or WRITES_DISABLED_REFUSAL
        reference = reference.strip()
        if not reference or len(reference) > 200:
            return tool_error(ValueError("request_reference must be 1-200 characters"))
        try:
            payload = json.loads(payload_json)
            if not isinstance(payload, dict):
                raise ValueError("payload_json must be a JSON object")
        except ValueError as exc:
            return tool_error(exc)
        seed = f"{identity.tenant_id}|{identity.user_upn}|{action_type}|{reference}"
        request = {
            "action": action,
            "idempotency_key": str(uuid.uuid5(ACTION_NAMESPACE, f"idem|{seed}")),
            "confirmation_id": str(uuid.uuid5(ACTION_NAMESPACE, f"confirm|{seed}")),
            "expected_record_version": expected_record_version,
            "request_timestamp_utc": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "correlation_id": reference,
            "payload": payload,
        }
        try:
            prepared = self.actions.prepare(action_type, request, identity.headers())  # type: ignore[union-attr]
        except Exception as exc:
            return tool_error(exc)
        pending = dict(tool_context.state.get(STATE_PENDING_ACTIONS) or {})
        pending[reference] = {
            "action_type": action_type,
            "request": request,
            "confirmation_token": prepared["confirmation_token"],
            "prepared_invocation_id": getattr(tool_context, "invocation_id", ""),
            "user_upn": identity.user_upn,
        }
        tool_context.state[STATE_PENDING_ACTIONS] = pending
        return json.dumps({
            "status": "awaiting_user_confirmation",
            "request_reference": reference,
            "action_type": action_type,
            "action": action,
            "summary": prepared.get("summary"),
            "instruction": "Read this back and ask the user to confirm. Nothing has changed yet.",
        })

    def _confirm(self, reference: str, tool_context: Any) -> str:
        pending = dict(tool_context.state.get(STATE_PENDING_ACTIONS) or {})
        item = pending.get(reference.strip())
        if not item:
            return "Not performed: no prepared action matches that reference. Prepare it first."
        identity, denial = self._authorized(tool_context, item["action_type"])
        if denial or identity is None:
            return denial or WRITES_DISABLED_REFUSAL
        if identity.user_upn != item["user_upn"]:
            return "Not performed: the action was prepared by a different user."
        if item["prepared_invocation_id"] == getattr(tool_context, "invocation_id", None):
            return (
                "Not performed: the user has not confirmed yet. Read back the prepared change and "
                "wait for the user's explicit confirmation in their next message."
            )
        try:
            result = self.actions.commit(  # type: ignore[union-attr]
                item["action_type"], item["request"], item["confirmation_token"], identity.headers()
            )
        except Exception as exc:
            return tool_error(exc)
        pending.pop(reference.strip(), None)
        tool_context.state[STATE_PENDING_ACTIONS] = pending
        return json.dumps(result, default=str)
