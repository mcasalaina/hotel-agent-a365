"""Local evaluation entry point: `ask(prompt, session_id) -> {text, tool_calls, citations}`.

Runs the agent in-process with ADK's InMemoryRunner. Session state can carry the same
identity claims the Teams relay writes (user_upn, tenant_id, hotel_scopes, ...).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from google.adk.agents import BaseAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

from hotel_guest_agent.agent import APP_NAME, build_agent

DEFAULT_USER = "eval-user"


class LocalAgentSession:
    def __init__(self, agent: BaseAgent | None = None, user_id: str = DEFAULT_USER) -> None:
        self.runner = InMemoryRunner(agent=agent or build_agent(), app_name=APP_NAME)
        self.user_id = user_id
        self._sessions: set[str] = set()

    async def _ensure_session(self, session_id: str, state: dict[str, Any] | None) -> None:
        if session_id in self._sessions:
            return
        existing = await self.runner.session_service.get_session(
            app_name=APP_NAME, user_id=self.user_id, session_id=session_id
        )
        if existing is None:
            await self.runner.session_service.create_session(
                app_name=APP_NAME, user_id=self.user_id, session_id=session_id, state=state or {}
            )
        self._sessions.add(session_id)

    async def ask_async(self, prompt: str, session_id: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
        await self._ensure_session(session_id, state)
        message = types.Content(role="user", parts=[types.Part(text=prompt)])
        texts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        citations: list[dict[str, Any]] = []
        async for event in self.runner.run_async(user_id=self.user_id, session_id=session_id, new_message=message):
            for call in event.get_function_calls():
                tool_calls.append({"name": call.name, "args": dict(call.args or {})})
            for response in event.get_function_responses():
                if response.name == "search_hotel_knowledge":
                    citations.extend(_citations(response.response))
            if event.is_final_response() and event.content and event.content.parts:
                texts.extend(p.text for p in event.content.parts if p.text and not p.thought)
        return {"text": "\n".join(texts).strip(), "tool_calls": tool_calls, "citations": citations}


def _citations(response: Any) -> list[dict[str, Any]]:
    raw = response.get("result") if isinstance(response, dict) else response
    if not isinstance(raw, str) or raw.startswith("Error:"):
        return []
    try:
        return list(json.loads(raw).get("references") or [])
    except (ValueError, AttributeError):
        return []


_default: LocalAgentSession | None = None
# One persistent loop so async model clients created on the first call stay usable.
_loop: asyncio.AbstractEventLoop | None = None


def ask(prompt: str, session_id: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
    global _default, _loop
    if _default is None:
        _default = LocalAgentSession()
    if _loop is None:
        _loop = asyncio.new_event_loop()
    return _loop.run_until_complete(_default.ask_async(prompt, session_id, state))
