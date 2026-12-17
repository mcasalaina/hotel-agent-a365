"""Call the ADK agent on Vertex AI Agent Engine as the federated Teams user.

Uses the AdkApp class methods over REST:
  :query        async_create_session / async_list_sessions
  :streamQuery  async_stream_query (server-sent events, one ADK event per `data:` line)
"""

from __future__ import annotations

import json
from typing import AsyncIterator

from .http import HttpClient


def _headers(access_token: str, project_id: str) -> dict:
    # x-goog-user-project bills the federated principal's calls to the hotel project.
    return {"Authorization": f"Bearer {access_token}", "x-goog-user-project": project_id}


def event_text(event: dict) -> str:
    """Guest-visible text of one ADK event: model text parts only, no thoughts or tool traffic."""
    if event.get("partial"):
        return ""
    content = event.get("content") or {}
    if content.get("role") not in (None, "model"):
        return ""
    texts = []
    for part in content.get("parts") or []:
        if part.get("thought") or "function_call" in part or "function_response" in part:
            continue
        if part.get("text"):
            texts.append(part["text"])
    return "".join(texts)


def parse_stream_line(line: str) -> dict | None:
    if line.startswith(":"):
        return None  # SSE comment / keep-alive
    if line.startswith("data:"):
        line = line[5:].strip()
    if not line or line == "[DONE]":
        return None
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class AgentEngineClient:
    def __init__(self, http: HttpClient, engine_url: str, project_id: str):
        self._http = http
        self._url = engine_url
        self._project = project_id

    async def create_session(self, access_token: str, user_id: str, state: dict) -> str:
        response = await self._http.post_json(
            f"{self._url}:query",
            {"class_method": "async_create_session", "input": {"user_id": user_id, "state": state}},
            headers=_headers(access_token, self._project),
        )
        session_id = (response.get("output") or {}).get("id")
        if not session_id:
            raise ValueError("Agent Engine returned no session ID")
        return session_id

    async def find_session(self, access_token: str, user_id: str, conversation_id: str) -> str | None:
        response = await self._http.post_json(
            f"{self._url}:query",
            {"class_method": "async_list_sessions", "input": {"user_id": user_id}},
            headers=_headers(access_token, self._project),
        )
        output = response.get("output") or {}
        sessions = output.get("sessions", []) if isinstance(output, dict) else []
        matches = []
        for session in sessions:
            owner = session.get("userId") or session.get("user_id")
            state = session.get("state") or {}
            if owner == user_id and state.get("teams_conversation_id") == conversation_id and session.get("id"):
                updated = session.get("lastUpdateTime") or session.get("last_update_time") or 0
                matches.append((float(updated) if isinstance(updated, (int, float)) else 0.0, session["id"]))
        # A reset creates a newer session for the same conversation; the newest one wins.
        return max(matches)[1] if matches else None

    async def stream_query(self, access_token: str, user_id: str, session_id: str, message: str) -> AsyncIterator[dict]:
        lines = self._http.stream_lines(
            f"{self._url}:streamQuery?alt=sse",
            {"class_method": "async_stream_query",
             "input": {"user_id": user_id, "session_id": session_id, "message": message}},
            headers=_headers(access_token, self._project),
        )
        async for line in lines:
            event = parse_stream_line(line)
            if event is not None:
                yield event

    async def ask(self, access_token: str, user_id: str, session_id: str, message: str) -> str:
        """Return the final guest-visible answer: the last model event that has text."""
        answer = ""
        async for event in self.stream_query(access_token, user_id, session_id, message):
            if event.get("error_code") or event.get("error"):
                raise RuntimeError("agent run failed")
            text = event_text(event)
            if text:
                answer = text
        if not answer:
            raise RuntimeError("agent returned no answer")
        return answer
