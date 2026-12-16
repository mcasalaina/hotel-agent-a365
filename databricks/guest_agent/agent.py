"""Hotel guest-services agent on Databricks: the analog of the Foundry hosted agent.

Tools map one-to-one to the Foundry agent's hotel tools:
- search_hotel_knowledge: Vector Search over approved documents (Foundry IQ analog), with the same
  property and validity-window filters.
- query_hotel_operations_data: the Hotel Operations Genie Agent (Fabric Data Agent analog).
- manage_reservation: the HotelReservationAction serverless job, then a SQL reread (Fabric notebook analog).
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Generator
from uuid import NAMESPACE_URL, uuid4, uuid5

import mlflow
from databricks.sdk import WorkspaceClient
from mlflow.entities import SpanType
from mlflow.models import ModelConfig
from mlflow.pyfunc import ResponsesAgent
from mlflow.types.responses import (
    ResponsesAgentRequest,
    ResponsesAgentResponse,
    ResponsesAgentStreamEvent,
)
from openai import OpenAI

from unity_gateway import gateway_client

def development_config() -> dict[str, Any]:
    """Local runs read the checked-in files; the logged model carries the same values as model_config."""
    import yaml

    folder = Path(__file__).parent
    config = yaml.safe_load((folder / "agent_config.yaml").read_text(encoding="utf-8"))
    return {**config, "instructions": (folder / "agent-instructions.md").read_text(encoding="utf-8")}


CONFIG = ModelConfig(development_config=development_config() if Path(__file__).with_name("agent_config.yaml").exists() else None)
SHARED_PROPERTY_ID = "chain-wide"
MAX_TOOL_ROUNDS = 12
MAX_RESULT_ROWS = 60
PROPERTY_CONFIRMATION = re.compile(r"\bconfirmed\s+from\s+hotel\s+data\s*:\s*(HTL-\d{3})\b", re.IGNORECASE)
PROPERTY_ID = re.compile(r"HTL-\d{3}")
RELATIVE_DATE = re.compile(
    r"\b(today|tomorrow|yesterday|next week|this week|last week|next \d+ days?|upcoming)\b", re.IGNORECASE)
CHAIN_WIDE = re.compile(
    r"\b(chain[- ]wide|all (?:hotel )?(?:hotels|properties)|"
    r"every (?:hotel )?(?:hotel|property)|each (?:hotel )?(?:hotel|property))\b", re.IGNORECASE)
RESERVATION_TOPIC = re.compile(r"\b(reservations?|bookings?|booked|arrivals?|arriving|check[- ]?ins?)\b",
                               re.IGNORECASE)
# Same coordination directive the Foundry agent appends to every Fabric Data Agent question.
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
    "a table with exactly 20 rows using property name and count only, and include properties with "
    "zero matching records. For a forward-looking reservation window, interpret reservations as "
    "arrivals by check_in with status future or arriving unless the user explicitly asks for records "
    "created or booked during the window. For an exact reservation, folio, dispute, request, or "
    "work-order identifier, search the full record history and do not apply a date window unless "
    "the user explicitly requests one."
)
NEGATIVE_VERIFICATION = ("could not be found", "does not exist", "no data was found", "not found")

TOOLS = [
    {"type": "function", "function": {
        "name": "search_hotel_knowledge",
        "description": (
            "Search approved hotel property, policy, dining, and operations knowledge. Returns the "
            "matching approved documents with their sources. Supply property_id and as_of when known. "
            "For a cross-source reservation lookup, first obtain property_id from "
            "query_hotel_operations_data and include 'Confirmed from hotel data: HTL-###' in the question."),
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string"},
            "property_id": {"type": "string", "pattern": "^HTL-0(0[1-9]|1[0-9]|20)$"},
            "as_of": {"type": "string", "description": "Effective date, YYYY-MM-DD."},
        }, "required": ["question"]},
    }},
    {"type": "function", "function": {
        "name": "query_hotel_operations_data",
        "description": (
            "Query governed hotel operations and guest-services data. Resolve hotels to their official "
            "names and return complete chain-wide breakdowns when requested. For named guests, resolve "
            "the exact guest ID before querying reservations, and search all statuses unless the caller "
            "explicitly asks for active or upcoming records. Internal identifiers are for tool "
            "coordination only and must not be shown to the user."),
        "parameters": {"type": "object", "properties": {"question": {"type": "string"}},
                       "required": ["question"]},
    }},
    {"type": "function", "function": {
        "name": "manage_reservation",
        "description": (
            "Create, change, or cancel a reservation after resolving the guest, hotel, room type, "
            "availability, price, currency, and policy with query_hotel_operations_data. An explicit "
            "request in the current conversation authorizes the requested action. Use a stable "
            "request_reference so retries do not duplicate a reservation."),
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["create", "change", "cancel"]},
            "request_reference": {"type": "string"},
            "guest_id": {"type": "string"}, "property_id": {"type": "string"},
            "room_type_id": {"type": "string"},
            "check_in": {"type": "string", "description": "YYYY-MM-DD"},
            "check_out": {"type": "string", "description": "YYYY-MM-DD"},
            "room_count": {"type": "integer", "minimum": 1},
            "rate_total": {"type": "number", "minimum": 0},
            "currency": {"type": "string"}, "channel": {"type": "string"},
            "cancellation_policy": {"type": "string"},
            "reservation_id": {"type": "string"},
            "status": {"type": "string"},
            "expected_record_version": {"type": "integer"},
        }, "required": ["action", "request_reference", "guest_id", "property_id", "room_type_id",
                        "check_in", "check_out", "room_count", "rate_total", "currency", "channel",
                        "cancellation_policy"]},
    }},
]


def instructions(today: date | None = None) -> str:
    current = today or datetime.now(UTC).date()
    text = CONFIG.get("instructions")
    return (
        f"{text.rstrip()}\n\nAuthoritative time context:\n"
        f"- Today's UTC date is {current.isoformat()}.\n"
        f"- A relative next-7-days window is {current.isoformat()} through "
        f"{(current + timedelta(days=6)).isoformat()}, inclusive.\n"
        "- Never infer the current date from model training data."
    )


def date_directive(question: str) -> str:
    if not RELATIVE_DATE.search(question):
        return ""
    current = datetime.now(UTC).date()
    return (f" Today's authoritative UTC date is {current.isoformat()}, and a relative next-7-days "
            f"window ends {(current + timedelta(days=6)).isoformat()}, inclusive.")


class HotelTools:
    def __init__(self, client: WorkspaceClient, config: dict[str, Any], gateway: OpenAI) -> None:
        self.client = client
        self.config = config
        self.gateway = gateway

    def api(self, method: str, path: str, body: dict | None = None) -> dict:
        return self.client.api_client.do(method, path, body=body) or {}

    def sql(self, statement: str, parameters: list[dict[str, str]]) -> list[dict[str, Any]]:
        result = self.api("POST", "/api/2.0/sql/statements", {
            "warehouse_id": self.config["warehouse_id"], "catalog": self.config["catalog"],
            "statement": statement, "parameters": parameters, "wait_timeout": "30s",
        })
        while result["status"]["state"] in {"PENDING", "RUNNING"}:
            time.sleep(2)
            result = self.api("GET", f"/api/2.0/sql/statements/{result['statement_id']}")
        if result["status"]["state"] != "SUCCEEDED":
            raise RuntimeError(f"SQL failed: {result['status'].get('error', {}).get('message')}")
        columns = [column["name"] for column in result["manifest"]["schema"]["columns"]]
        return [dict(zip(columns, row)) for row in result.get("result", {}).get("data_array", [])]

    @mlflow.trace(span_type=SpanType.RETRIEVER)
    def search_hotel_knowledge(self, question: str, property_id: str | None = None, as_of: str | None = None) -> str:
        if not question.strip():
            raise ValueError("question must not be empty")
        normalized = question.casefold()
        if "reservation" in normalized and "property" in normalized:
            match = PROPERTY_CONFIRMATION.search(question)
            if match is None or property_id != match.group(1).upper():
                raise ValueError("Cross-source reservation property lookup rejected: first wait for the hotel "
                                 "data result, then retry with 'Confirmed from hotel data: HTL-###' and the same "
                                 "property_id.")
        effective = date.fromisoformat(as_of or datetime.now(UTC).date().isoformat())
        key = int(effective.strftime("%Y%m%d"))
        filters: dict[str, Any] = {"valid_from_key <=": key, "valid_to_key >=": key}
        if property_id:
            if not PROPERTY_ID.fullmatch(property_id):
                raise ValueError("property_id must look like HTL-###")
            filters["property_id"] = [property_id, SHARED_PROPERTY_ID]
        columns = ["document_id", "title", "property_id", "category", "valid_from", "valid_to", "source_path", "content"]
        vector = self.gateway.embeddings.create(
            model=self.config["embedding_model_service"], input=question.strip()).data[0].embedding
        result = self.api("POST", f"/api/2.0/vector-search/indexes/{self.config['knowledge_index']}/query", {
            "query_vector": vector, "columns": columns, "num_results": 6,
            "filters_json": json.dumps(filters),
        })
        rows = result.get("result", {}).get("data_array", [])
        names = [column["name"] for column in result.get("manifest", {}).get("columns", [])]
        documents = [{key: value for key, value in zip(names, row) if key != "score"} for row in rows]
        return json.dumps({"as_of": effective.isoformat(), "documents": documents}, ensure_ascii=False)

    def ask_genie(self, question: str) -> str:
        space = f"/api/2.0/genie/spaces/{self.config['genie_space_id']}"
        started = self.api("POST", f"{space}/start-conversation", {"content": question})
        resource = f"{space}/conversations/{started['conversation']['id']}/messages/{started['message']['id']}"
        deadline = time.monotonic() + 240
        while True:
            message = self.api("GET", resource)
            if message["status"] == "COMPLETED":
                break
            if message["status"] in {"FAILED", "CANCELLED"} or time.monotonic() > deadline:
                raise RuntimeError(f"Hotel data query ended as {message['status']}: {message.get('error')}")
            time.sleep(2)
        parts = []
        for attachment in message.get("attachments", []):
            if text := attachment.get("text", {}).get("content"):
                parts.append(text)
            if attachment.get("query"):
                statement = self.api("GET", f"{resource}/attachments/{attachment['attachment_id']}/query-result")["statement_response"]
                if statement.get("status", {}).get("state") != "SUCCEEDED":
                    continue
                columns = [column["name"] for column in statement["manifest"]["schema"]["columns"]]
                rows = statement.get("result", {}).get("data_array", [])
                parts.append(" | ".join(columns))
                parts.extend(" | ".join("" if value is None else str(value) for value in row)
                             for row in rows[:MAX_RESULT_ROWS])
                if len(rows) > MAX_RESULT_ROWS:
                    parts.append(f"({len(rows) - MAX_RESULT_ROWS} more rows omitted)")
        return "\n".join(parts) or "No data was returned."

    @mlflow.trace(span_type=SpanType.TOOL)
    def query_hotel_operations_data(self, question: str) -> str:
        if not question.strip():
            raise ValueError("question must not be empty")
        # The Foundry tool split every chain-wide question into reservation counts, which made
        # "rooms in each property" return booked room-nights. Only split reservation questions.
        if CHAIN_WIDE.search(question) and RESERVATION_TOPIC.search(question):
            facts = self.ask_genie(
                f"{question.strip()} Use reservation facts only. Do not query the property roster. For an "
                "active forward-looking reservation window, filter check_in to the requested inclusive date "
                "range and status to future or arriving. Group by property_id and return property_id and "
                f"count for every nonzero group.{date_directive(question)}")
            roster = self.ask_genie("Return the complete Hotel roster as exactly 20 property_id and official "
                                    "property name pairs. Do not query reservations.")
            return (f"Reservation counts by internal property key:\n{facts}\n\nOfficial hotel roster:\n{roster}\n\n"
                    "Join the two results by property_id. In the final answer, show every official hotel name "
                    "and its count, use zero for missing count groups, and do not show IDs.")
        return self.ask_genie(f"{question.strip()}{PROPERTY_CONTEXT_DIRECTIVE}{date_directive(question)}")

    def reread(self, reservation_id: str) -> dict[str, Any] | None:
        rows = self.sql(
            f"SELECT r.reservation_id, r.guest_id, g.first_name, g.last_name, r.property_id, p.name AS property_name, "
            f"r.room_type_id, rt.name AS room_type_name, r.check_in, r.check_out, r.status, r.room_count, "
            f"r.rate_total, r.currency, r.cancellation_policy, r.record_version, r.last_confirmation_id "
            f"FROM {self.config['guest_services_schema']}.reservations r "
            f"LEFT JOIN {self.config['guest_services_schema']}.guests g USING (guest_id) "
            f"LEFT JOIN {self.config['operations_schema']}.properties p USING (property_id) "
            f"LEFT JOIN {self.config['operations_schema']}.room_types rt USING (room_type_id) "
            "WHERE r.reservation_id = :reservation_id",
            [{"name": "reservation_id", "value": reservation_id}])
        return rows[0] if rows else None

    @mlflow.trace(span_type=SpanType.TOOL)
    def manage_reservation(self, action: str, request_reference: str, guest_id: str, property_id: str,
                           room_type_id: str, check_in: str, check_out: str, room_count: int,
                           rate_total: float, currency: str, channel: str, cancellation_policy: str,
                           reservation_id: str = "", status: str = "future",
                           expected_record_version: int | None = None) -> str:
        action = action.strip().lower()
        if action not in {"create", "change", "cancel"}:
            raise ValueError("action must be create, change, or cancel")
        if not request_reference.strip():
            raise ValueError("request_reference must not be empty")
        if room_count < 1 or rate_total < 0:
            raise ValueError("room_count must be at least 1 and rate_total must not be negative")
        start, end = date.fromisoformat(check_in), date.fromisoformat(check_out)
        if end <= start:
            raise ValueError("check_out must be after check_in")
        # Same deterministic identifiers as the Foundry tool, so retries replay instead of duplicating.
        reference = request_reference.strip()
        reservation_id = reservation_id.strip() or "RES-" + uuid5(NAMESPACE_URL, f"reservation:{reference}").hex[:12].upper()
        confirmation_id = str(uuid5(NAMESPACE_URL, f"confirmation:{reference}"))
        idempotency_key = str(uuid5(NAMESPACE_URL, f"reservation:{action}:{reference}:{reservation_id}"))
        existing = self.reread(reservation_id)
        if action == "create" and existing and existing["last_confirmation_id"] == confirmation_id:
            return json.dumps({"status": "idempotent_replay", "reservation_id": reservation_id,
                               "persisted_record": existing})
        payload = {
            "reservation_id": reservation_id, "guest_id": guest_id.strip(), "property_id": property_id.strip(),
            "room_type_id": room_type_id.strip(), "check_in": start.isoformat(), "check_out": end.isoformat(),
            "status": "cancelled" if action == "cancel" else status.strip(),
            "cancellation_policy": cancellation_policy.strip(), "room_count": room_count,
            "rate_total": round(float(rate_total), 2), "currency": currency.strip(), "channel": channel.strip(),
        }
        if any(not str(value).strip() for value in payload.values()):
            raise ValueError("reservation fields must not be empty")
        version = expected_record_version or (int(existing["record_version"]) if existing else 1)
        run = self.api("POST", "/api/2.2/jobs/run-now", {"job_id": int(self.config["reservation_job_id"]), "job_parameters": {
            "action": action, "confirmation_id": confirmation_id, "idempotency_key": idempotency_key,
            "expected_record_version": str(version),
            "request_timestamp_utc": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "request_payload_json": json.dumps(payload, sort_keys=True),
            "workspace_id": self.config["catalog"],
            "hotel_guest_services_lakehouse_id": self.config["guest_services_schema"],
            "hotel_operations_lakehouse_id": self.config["operations_schema"],
        }})
        deadline = time.monotonic() + 270
        while True:
            state = self.api("GET", f"/api/2.2/jobs/runs/get?run_id={run['run_id']}")["state"]
            if state["life_cycle_state"] in {"TERMINATED", "SKIPPED", "INTERNAL_ERROR"}:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("The reservation system did not finish in time.")
            time.sleep(5)
        persisted = self.reread(reservation_id)
        if persisted and persisted["last_confirmation_id"] == confirmation_id:
            return json.dumps({"status": "committed" if state.get("result_state") == "SUCCESS" else "idempotent_replay",
                               "reservation_id": reservation_id, "persisted_record": persisted})
        raise RuntimeError(f"Reservation {action} did not complete: {state.get('state_message') or state.get('result_state')}")


def client() -> WorkspaceClient:
    """Use the agent's own service principal when deployed; local runs use the caller's default auth."""
    client_id = os.environ.get("HOTEL_AGENT_CLIENT_ID")
    if client_id:
        return WorkspaceClient(host=os.environ["DATABRICKS_HOST"], client_id=client_id,
                               client_secret=os.environ["HOTEL_AGENT_CLIENT_SECRET"], auth_type="oauth-m2m")
    return WorkspaceClient()


class HotelServicingAgent(ResponsesAgent):
    def __init__(self) -> None:
        self.config = CONFIG.to_dict()
        self.client = client()
        self.llm = gateway_client(self.client, "guest-agent")
        self.tools = HotelTools(self.client, self.config, self.llm)

    @mlflow.trace(span_type=SpanType.TOOL)
    def call_tool(self, name: str, arguments: str) -> str:
        handler = {"search_hotel_knowledge": self.tools.search_hotel_knowledge,
                   "query_hotel_operations_data": self.tools.query_hotel_operations_data,
                   "manage_reservation": self.tools.manage_reservation}.get(name)
        if handler is None:
            return f"Error: unknown tool {name}"
        try:
            return handler(**json.loads(arguments or "{}"))
        except Exception as error:  # The model sees the failure and must report it plainly.
            return f"Error: {type(error).__name__}: {error}"

    def predict(self, request: ResponsesAgentRequest) -> ResponsesAgentResponse:
        events = [event.item for event in self.predict_stream(request) if event.type == "response.output_item.done"]
        return ResponsesAgentResponse(output=events, custom_outputs=request.custom_inputs)

    def predict_stream(self, request: ResponsesAgentRequest) -> Generator[ResponsesAgentStreamEvent, None, None]:
        messages = [{"role": "system", "content": instructions()},
                    *self.prep_msgs_for_cc_llm([item.model_dump() for item in request.input])]
        for _ in range(MAX_TOOL_ROUNDS):
            response = self.llm.chat.completions.create(
                model=self.config["llm_model_service"], messages=messages, tools=TOOLS,
                parallel_tool_calls=False, max_tokens=4096)
            message = response.choices[0].message
            if not message.tool_calls:
                yield ResponsesAgentStreamEvent(type="response.output_item.done", item=self.create_text_output_item(
                    response_text(message.content), str(uuid4())))
                return
            messages.append({"role": "assistant", "content": response_text(message.content),
                             "tool_calls": [call.model_dump() for call in message.tool_calls]})
            for call in message.tool_calls:
                yield ResponsesAgentStreamEvent(type="response.output_item.done", item=self.create_function_call_item(
                    str(uuid4()), call.id, call.function.name, call.function.arguments))
                output = self.call_tool(call.function.name, call.function.arguments)
                yield ResponsesAgentStreamEvent(type="response.output_item.done",
                                                item=self.create_function_call_output_item(call.id, output))
                messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
        yield ResponsesAgentStreamEvent(type="response.output_item.done", item=self.create_text_output_item(
            "I'm sorry, I couldn't finish that request. Please try again or contact the front desk.", str(uuid4())))


def response_text(content) -> str:
    """Return the answer text. Reasoning models such as Qwen 3.5 return a list of reasoning and text parts."""
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content
                       if isinstance(part, dict) and part.get("type") == "text")
    return content or ""


mlflow.openai.autolog()
AGENT = HotelServicingAgent()
mlflow.models.set_model(AGENT)
