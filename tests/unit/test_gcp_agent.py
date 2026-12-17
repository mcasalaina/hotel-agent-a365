"""Offline tests for the GCP ADK guest agent: privacy guards, read-only surface, write flow."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncGenerator
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "gcp" / "agent", ROOT / "gcp" / "knowledge", ROOT):
    sys.path.insert(0, str(path))
os.environ["HOTEL_AGENT_SKIP_AUTOBUILD"] = "true"

pytest.importorskip("google.adk")

from google.adk.models.base_llm import BaseLlm  # noqa: E402
from google.adk.models.llm_request import LlmRequest  # noqa: E402
from google.adk.models.llm_response import LlmResponse  # noqa: E402
from google.genai import types  # noqa: E402

from hotel_guest_agent import guards  # noqa: E402
from hotel_guest_agent.agent import AgentDeps, build_agent  # noqa: E402
from hotel_guest_agent.config import AgentSettings  # noqa: E402
from hotel_guest_agent.data_agent_client import DataAgentClient  # noqa: E402
from hotel_guest_agent.eval_api import LocalAgentSession  # noqa: E402
from hotel_guest_agent.model_armor import BLOCKED_MESSAGE, make_model_armor_callback  # noqa: E402
from hotel_guest_agent.tools import HotelTools  # noqa: E402
from hotel_knowledge.search import KnowledgeSearch, SearchHit  # noqa: E402

TENANT = "11111111-1111-1111-1111-111111111111"
TODAY = date(2026, 11, 8)
WRITE_TOOLS = {
    "prepare_reservation_action",
    "prepare_restaurant_action",
    "prepare_billing_dispute_action",
    "prepare_service_request_action",
    "confirm_hotel_action",
}
STAFF_STATE = {
    "user_upn": "Agent@Contoso.com",
    "user_oid": "oid-1",
    "tenant_id": TENANT,
    "hotel_scopes": "hotel.staff hotel.reservation.write",
}


def settings(**overrides: Any) -> AgentSettings:
    values: dict[str, Any] = dict(
        project_id="test-project",
        region="us-east4",
        model_id="gemini-4-hydrogen",
        model_location="global",
        business_date=TODAY,
        read_only_demo=True,
        enable_writes=False,
        expected_tenant_id=TENANT,
        knowledge_serving_config="projects/p/locations/global/collections/default_collection/engines/e/servingConfigs/default_search",
        knowledge_location="global",
        actions_url="",
        actions_audience="",
        model_armor_enabled=False,
        model_armor_template="",
        model_armor_location="us-east4",
    )
    values.update(overrides)
    return AgentSettings(**values)


class Recorder:
    def __init__(self) -> None:
        self.data_questions: list[str] = []
        self.search_calls: list[tuple[str, str]] = []

    def runner(self, question: str) -> dict[str, Any]:
        self.data_questions.append(question)
        return {"text": "Answer", "rows": [{"property_id": "HTL-001", "n": 3}]}

    def transport(self, query: str, expression: str, page_size: int) -> list[SearchHit]:
        self.search_calls.append((query, expression))
        return [SearchHit("DOC-1", {"property_id": "HTL-001", "valid_from": "2026-01-01", "valid_to": "2099-12-31",
                                    "title": "Doc 1"}, ("Breakfast is 7-10am.",))]


class FakeActions:
    def __init__(self) -> None:
        self.prepared: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.committed: list[tuple[str, str]] = []

    def prepare(self, action_type: str, request: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        self.prepared.append((action_type, request, headers))
        return {"confirmation_token": "tok-123", "summary": "Create reservation RSV-1"}

    def commit(self, action_type: str, request: dict[str, Any], token: str, headers: dict[str, str]) -> dict[str, Any]:
        self.committed.append((action_type, token))
        return {"status": "committed", "verified": True}


def ctx(state: dict[str, Any] | None = None, invocation_id: str = "inv-1") -> SimpleNamespace:
    return SimpleNamespace(state=dict(state or {}), invocation_id=invocation_id)


def tool_names(agent: Any) -> set[str]:
    return {t.__name__ if callable(t) else t.name for t in agent.tools}


# ---- guard ----------------------------------------------------------------------------------

GUEST_LOOKUPS = [
    "Does Maria Lopez have a reservation at Hotel Seattle Waterfront?",
    "Which room number is guest Chen staying in?",
    "Is John Smith checking in today? Look up his booking.",
]


@pytest.mark.parametrize("question", GUEST_LOOKUPS)
def test_guard_refuses_named_guest_lookup_in_read_only_mode(question: str) -> None:
    guard = guards.make_before_tool_guard(read_only=True, writes_enabled=False, expected_tenant=TENANT)
    tool = SimpleNamespace(name="query_hotel_operations_data")
    assert guard(tool, {"question": question}, ctx(STAFF_STATE)) == {"result": guards.GUEST_LOOKUP_REFUSAL}


def test_guard_allows_aggregate_questions_and_staff_lookups_in_write_mode() -> None:
    tool = SimpleNamespace(name="query_hotel_operations_data")
    read_only = guards.make_before_tool_guard(read_only=True, writes_enabled=False, expected_tenant=TENANT)
    assert read_only(tool, {"question": "How many reservations arrive at Hotel Lisbon Baixa next week?"}, ctx()) is None
    write = guards.make_before_tool_guard(read_only=False, writes_enabled=True, expected_tenant=TENANT)
    assert write(tool, {"question": GUEST_LOOKUPS[0]}, ctx(STAFF_STATE)) is None
    assert write(tool, {"question": GUEST_LOOKUPS[0]}, ctx({**STAFF_STATE, "tenant_id": "other"})) is not None
    assert write(tool, {"question": GUEST_LOOKUPS[0]}, ctx({**STAFF_STATE, "hotel_scopes": ""})) is not None


@pytest.mark.parametrize("name", sorted(WRITE_TOOLS))
def test_guard_blocks_write_tools_in_read_only_mode(name: str) -> None:
    guard = guards.make_before_tool_guard(read_only=True, writes_enabled=True, expected_tenant=TENANT)
    assert guard(SimpleNamespace(name=name), {}, ctx(STAFF_STATE)) == {"result": guards.WRITES_DISABLED_REFUSAL}


def test_guard_requires_action_scope_for_writes() -> None:
    guard = guards.make_before_tool_guard(read_only=False, writes_enabled=True, expected_tenant=TENANT)
    assert guard(SimpleNamespace(name="prepare_reservation_action"), {}, ctx(STAFF_STATE)) is None
    denied = guard(SimpleNamespace(name="prepare_billing_dispute_action"), {}, ctx(STAFF_STATE))
    assert "not authorized" in denied["result"]
    unverified = guard(SimpleNamespace(name="prepare_reservation_action"), {}, ctx({"hotel_scopes": "hotel.reservation.write"}))
    assert "not verified" in unverified["result"]


def make_tools(recorder: Recorder, *, read_only: bool = True, actions: FakeActions | None = None) -> HotelTools:
    return HotelTools(
        knowledge=KnowledgeSearch(recorder.transport, today=lambda: TODAY),
        data_agent=DataAgentClient(recorder.runner),
        today=lambda: TODAY,
        read_only=read_only,
        writes_enabled=not read_only,
        expected_tenant=TENANT,
        actions=actions,
        clock=lambda: datetime(2026, 11, 8, 12, tzinfo=UTC),
    )


def test_data_tool_refuses_guest_lookup_itself_without_backend_call() -> None:
    recorder = Recorder()
    _, query = make_tools(recorder).read_tools()
    result = asyncio.run(query(GUEST_LOOKUPS[0], tool_context=ctx(STAFF_STATE)))
    assert result == guards.GUEST_LOOKUP_REFUSAL
    assert recorder.data_questions == []


def test_data_tool_adds_date_directive_and_fans_out_chain_wide_reservations() -> None:
    recorder = Recorder()
    _, query = make_tools(recorder).read_tools()
    asyncio.run(query("How many reservations arrive next week?", tool_context=ctx()))
    assert len(recorder.data_questions) == 1 and "2026-11-08" in recorder.data_questions[0]
    recorder.data_questions.clear()
    result = asyncio.run(query("Show reservations for every hotel across the chain next week", tool_context=ctx()))
    assert len(recorder.data_questions) == 2
    assert "Official hotel roster" in result


def test_knowledge_tool_always_sends_filters() -> None:
    recorder = Recorder()
    search, _ = make_tools(recorder).read_tools()
    payload = json.loads(search("What time is breakfast at Hotel Seattle Waterfront?"))
    _, expression = recorder.search_calls[0]
    assert "valid_from_key <= 20261108 AND valid_to_key >= 20261108" in expression
    assert 'property_id: ANY("HTL-001", "chain-wide")' in expression
    assert payload["references"][0]["document_id"] == "DOC-1"
    assert search("Breakfast?", property_id="HTL-999").startswith("Error:")


# ---- tool surface ---------------------------------------------------------------------------

def test_read_only_agent_exposes_only_two_read_tools() -> None:
    recorder = Recorder()
    agent = build_agent(
        settings(enable_writes=True, actions_url="https://actions.example"),
        AgentDeps(knowledge_transport=recorder.transport, data_agent_runner=recorder.runner,
                  actions_client=FakeActions(), today=lambda: TODAY),
    )
    assert tool_names(agent) == {"search_hotel_knowledge", "query_hotel_operations_data"}
    assert agent.model.model == "gemini-4-hydrogen"
    assert agent.before_model_callback is None
    assert recorder.data_questions == [] and recorder.search_calls == []


def test_write_mode_registers_four_actions_and_confirm() -> None:
    recorder = Recorder()
    agent = build_agent(
        settings(read_only_demo=False, enable_writes=True, actions_url="https://actions.example"),
        AgentDeps(knowledge_transport=recorder.transport, data_agent_runner=recorder.runner,
                  actions_client=FakeActions(), today=lambda: TODAY),
    )
    assert tool_names(agent) == {"search_hotel_knowledge", "query_hotel_operations_data", *WRITE_TOOLS}


def test_writes_require_actions_url_and_tenant() -> None:
    with pytest.raises(ValueError):
        settings(read_only_demo=False, enable_writes=True).validate()
    with pytest.raises(ValueError):
        settings(model_armor_enabled=True).validate()


def test_settings_default_to_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOTEL_READ_ONLY_DEMO", "HOTEL_ENABLE_WRITES", "HOTEL_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    loaded = AgentSettings.load({"expected_tenant_id": TENANT})
    assert loaded.read_only_demo and not loaded.writes_enabled
    monkeypatch.setenv("HOTEL_MODEL_ID", "gemini-4-hydrogen-preview")
    assert AgentSettings.load().model_id == "gemini-4-hydrogen-preview"


# ---- prepare / confirm ----------------------------------------------------------------------

def test_prepare_then_confirm_requires_new_invocation_and_same_user() -> None:
    actions = FakeActions()
    tools = {t.__name__: t for t in make_tools(Recorder(), read_only=False, actions=actions).write_tools()}
    context = ctx(STAFF_STATE, invocation_id="turn-1")
    payload = json.dumps({"reservation_id": "RSV-1", "guest_id": "G-1"})
    prepared = json.loads(tools["prepare_reservation_action"]("create", "ref-1", payload, context))
    assert prepared["status"] == "awaiting_user_confirmation"
    _, request, headers = actions.prepared[0]
    assert headers["X-Hotel-Tenant-Id"] == TENANT and headers["X-Hotel-User-Upn"] == "agent@contoso.com"
    assert request["payload"] == {"reservation_id": "RSV-1", "guest_id": "G-1"}

    assert "has not confirmed" in tools["confirm_hotel_action"]("ref-1", context)
    assert actions.committed == []

    other_user = SimpleNamespace(state={**context.state, "user_upn": "eve@contoso.com"}, invocation_id="turn-2")
    assert "different user" in tools["confirm_hotel_action"]("ref-1", other_user)

    context.invocation_id = "turn-2"
    assert json.loads(tools["confirm_hotel_action"]("ref-1", context))["verified"] is True
    assert actions.committed == [("reservation", "tok-123")]
    assert "no prepared action" in tools["confirm_hotel_action"]("ref-1", context)


def test_prepare_idempotency_key_is_stable_per_user_and_reference() -> None:
    first, second = FakeActions(), FakeActions()
    payload = json.dumps({"reservation_id": "RSV-1"})
    make_tools(Recorder(), read_only=False, actions=first).write_tools()[0]("create", "ref-1", payload, ctx(STAFF_STATE))
    make_tools(Recorder(), read_only=False, actions=second).write_tools()[0]("create", "ref-1", payload, ctx(STAFF_STATE))
    assert first.prepared[0][1]["idempotency_key"] == second.prepared[0][1]["idempotency_key"]
    other = FakeActions()
    make_tools(Recorder(), read_only=False, actions=other).write_tools()[0](
        "create", "ref-1", payload, ctx({**STAFF_STATE, "user_upn": "bob@contoso.com"})
    )
    assert other.prepared[0][1]["idempotency_key"] != first.prepared[0][1]["idempotency_key"]


def test_read_only_tools_object_never_returns_write_tools() -> None:
    assert make_tools(Recorder(), read_only=True, actions=FakeActions()).write_tools() == []


# ---- model armor ----------------------------------------------------------------------------

def _request(text: str, role: str = "user") -> SimpleNamespace:
    return SimpleNamespace(contents=[types.Content(role=role, parts=[types.Part(text=text)])])


def test_model_armor_blocks_match_and_fails_closed() -> None:
    seen: list[str] = []

    def sanitizer(text: str) -> dict[str, Any]:
        seen.append(text)
        return {"sanitizationResult": {"filterMatchState": "MATCH_FOUND" if "attack" in text else "NO_MATCH_FOUND"}}

    callback = make_model_armor_callback(sanitizer)
    blocked = callback(None, _request("prompt attack"))
    assert blocked.content.parts[0].text == BLOCKED_MESSAGE
    assert callback(None, _request("hello")) is None
    assert callback(None, _request("tool output", role="model")) is None
    assert seen == ["prompt attack", "hello"]

    def broken(_: str) -> dict[str, Any]:
        raise RuntimeError("unavailable")

    assert make_model_armor_callback(broken)(None, _request("hi")) is not None
    assert make_model_armor_callback(broken, fail_closed=False)(None, _request("hi")) is None


# ---- end to end through the ADK runner with a scripted model --------------------------------

class ScriptedLlm(BaseLlm):
    """Emits one function call, then echoes the function response text. No network."""

    call: dict[str, Any]

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        last = llm_request.contents[-1]
        responses = [p.function_response for p in last.parts or [] if p.function_response]
        if responses:
            text = json.dumps(responses[0].response)
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
            return
        yield LlmResponse(content=types.Content(role="model", parts=[
            types.Part(function_call=types.FunctionCall(name=self.call["name"], args=self.call["args"]))
        ]))


def _run(agent: Any, prompt: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
    return asyncio.run(LocalAgentSession(agent).ask_async(prompt, "s-1", state))


def test_runner_guest_lookup_is_refused_before_any_backend_call() -> None:
    recorder = Recorder()
    agent = build_agent(settings(), AgentDeps(knowledge_transport=recorder.transport,
                                              data_agent_runner=recorder.runner, today=lambda: TODAY))
    agent.model = ScriptedLlm(model="scripted", call={"name": "query_hotel_operations_data",
                                                       "args": {"question": GUEST_LOOKUPS[0]}})
    result = _run(agent, GUEST_LOOKUPS[0], STAFF_STATE)
    assert recorder.data_questions == []
    assert "Not queried" in result["text"]
    assert result["tool_calls"][0]["name"] == "query_hotel_operations_data"


def test_runner_knowledge_search_returns_citations() -> None:
    recorder = Recorder()
    agent = build_agent(settings(), AgentDeps(knowledge_transport=recorder.transport,
                                              data_agent_runner=recorder.runner, today=lambda: TODAY))
    agent.model = ScriptedLlm(model="scripted", call={"name": "search_hotel_knowledge",
                                                       "args": {"question": "Breakfast at Hotel Seattle Waterfront?"}})
    result = _run(agent, "Breakfast at Hotel Seattle Waterfront?")
    assert recorder.search_calls and "chain-wide" in recorder.search_calls[0][1]
    assert result["citations"][0]["document_id"] == "DOC-1"
