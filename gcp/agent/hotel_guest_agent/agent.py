"""Hotel guest-services ADK agent (Agent Engine deployable).

Exports `root_agent` and `app`. Construction makes no network calls: Gemini, Agent Search,
the data agent, and the actions service are only contacted when a tool or the model runs.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.apps import App
from google.adk.models import Gemini

from hotel_guest_agent.actions_client import ActionsClient
from hotel_guest_agent.config import AgentSettings
from hotel_guest_agent.data_agent_client import DataAgentClient, DataAgentRunner, default_runner
from hotel_guest_agent.guards import make_before_tool_guard
from hotel_guest_agent.model_armor import Sanitizer, make_model_armor_callback, rest_sanitizer
from hotel_guest_agent.tools import HotelTools
from hotel_knowledge.search import KnowledgeSearch, SearchTransport, discovery_engine_transport

APP_NAME = "hotel_guest_agent"
INSTRUCTIONS = (Path(__file__).with_name("instructions.md")).read_text(encoding="utf-8")
READ_ONLY_ADDENDUM = (
    "\n\nThis demo is read-only. You may explain reservation requirements and look up synthetic "
    "records, but cannot create, change, or cancel a reservation, restaurant booking, billing "
    "dispute, or service request, send email, or access workplace data. Never claim these actions "
    "were performed."
)
WRITE_ADDENDUM = (
    "\n\nHotel changes: use the prepare_* tools to stage a reservation, restaurant, billing-dispute, "
    "or service-request change, read the summary back, and ask the user to confirm. Only after the "
    "user explicitly confirms in a later message, call confirm_hotel_action with the same request "
    "reference. Resolve internal identifiers yourself with query_hotel_operations_data; never ask "
    "the user for internal IDs. Never claim success until confirm_hotel_action returns a verified "
    "result. If a tool says 'Not performed', explain plainly that the change was not made."
)


@dataclass
class AgentDeps:
    knowledge_transport: SearchTransport | None = None
    data_agent_runner: DataAgentRunner | None = None
    actions_client: ActionsClient | None = None
    model_armor_sanitizer: Sanitizer | None = None
    today: Callable[[], date] | None = None


def _lazy_transport(settings: AgentSettings) -> SearchTransport:
    holder: dict[str, SearchTransport] = {}

    def transport(query: str, expression: str, page_size: int):
        if "t" not in holder:
            holder["t"] = discovery_engine_transport(
                settings.knowledge_serving_config, location=settings.knowledge_location
            )
        return holder["t"](query, expression, page_size)

    return transport


def build_instruction(settings: AgentSettings, today: Callable[[], date]) -> Callable[[Any], str]:
    addendum = WRITE_ADDENDUM if settings.writes_enabled else READ_ONLY_ADDENDUM

    def instruction(_context: Any) -> str:
        return (
            f"{INSTRUCTIONS}{addendum}\n\nToday's authoritative UTC date is {today().isoformat()}. "
            "Use it for relative dates."
        )

    return instruction


def build_agent(settings: AgentSettings | None = None, deps: AgentDeps | None = None) -> LlmAgent:
    settings = settings or AgentSettings.load()
    deps = deps or AgentDeps()
    today = deps.today or (lambda: settings.business_date or datetime.now(UTC).date())
    knowledge = KnowledgeSearch(deps.knowledge_transport or _lazy_transport(settings), today=today)
    data_agent = DataAgentClient(deps.data_agent_runner or default_runner(settings.data_agent_config))
    actions = None
    if settings.writes_enabled:
        actions = deps.actions_client or ActionsClient(settings.actions_url, settings.actions_audience)
    tools = HotelTools(
        knowledge=knowledge,
        data_agent=data_agent,
        today=today,
        read_only=settings.read_only_demo,
        writes_enabled=settings.writes_enabled,
        expected_tenant=settings.expected_tenant_id,
        actions=actions,
    )
    tool_list = tools.read_tools() + tools.write_tools()
    before_model = None
    if settings.model_armor_enabled:
        sanitizer = deps.model_armor_sanitizer or rest_sanitizer(
            settings.project_id, settings.model_armor_location, settings.model_armor_template
        )
        before_model = make_model_armor_callback(sanitizer)
    model = Gemini(
        model=settings.model_id,
        client_kwargs={"enterprise": True, "project": settings.project_id or None, "location": settings.model_location},
    )
    return LlmAgent(
        name=APP_NAME,
        model=model,
        description="Guest-services orchestration for a fictional hotel chain.",
        instruction=build_instruction(settings, today),
        tools=tool_list,
        before_tool_callback=make_before_tool_guard(
            read_only=settings.read_only_demo,
            writes_enabled=settings.writes_enabled,
            expected_tenant=settings.expected_tenant_id,
        ),
        before_model_callback=before_model,
    )


def build_app(settings: AgentSettings | None = None, deps: AgentDeps | None = None) -> App:
    return App(name=APP_NAME, root_agent=build_agent(settings, deps))


if os.environ.get("HOTEL_AGENT_SKIP_AUTOBUILD") == "true":
    root_agent = None  # type: ignore[assignment]
    app = None  # type: ignore[assignment]
else:
    root_agent = build_agent()
    app = App(name=APP_NAME, root_agent=root_agent)
