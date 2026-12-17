"""Client for the GCP ADK hotel guest agent deployed on Vertex AI Agent Engine.

Interface shared by the rubric and standard suites:

    client.ask(prompt, session_id=None) -> {"text", "tool_calls", "citations", "session_id", "events"}

``tool_calls`` items are ``{"id", "name", "args", "output"}``. Calls go to the documented Agent
Engine REST methods (https://docs.cloud.google.com/agent-builder/agent-engine/use/adk):
``:query`` with ``class_method=async_create_session`` and ``:streamQuery?alt=sse`` with
``class_method=async_stream_query``. The engine resource comes from ``--engine``,
``GCP_AGENT_ENGINE`` or config ``agent_engine_id`` / ``agent.resource_name``.
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any, Iterable, Iterator, Protocol

from gcp.data_agent.common import load_config, session


class AgentClient(Protocol):
    def ask(self, prompt: str, session_id: str | None = None) -> dict[str, Any]: ...


def engine_resource(config: dict[str, Any], engine: str | None = None) -> str:
    value = (engine or os.environ.get("GCP_AGENT_ENGINE") or config.get("agent_engine_id")
             or (config.get("agent") or {}).get("resource_name") or (config.get("agent") or {}).get("engine_id"))
    if not value:
        raise ValueError("No Agent Engine: pass --engine, set GCP_AGENT_ENGINE, or add agent_engine_id to gcp/config.json")
    if value.startswith("projects/"):
        return value
    location = (config.get("agent") or {}).get("location") or config["region"]
    return f"projects/{config['project_id']}/locations/{location}/reasoningEngines/{value}"


def iter_events(lines: Iterable[bytes | str]) -> Iterator[dict[str, Any]]:
    """Agent Engine streams one JSON event per line (SSE ``data:`` prefixed with ``alt=sse``)."""
    for raw in lines:
        line = (raw.decode("utf-8") if isinstance(raw, bytes) else raw).strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line or line.startswith(":") or line.startswith("event:"):
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def _get(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def collapse(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Turn ADK events into final text, tool calls (with outputs) and citations."""
    events = list(events)
    texts: list[str] = []
    final = ""
    calls: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    citations: list[Any] = []
    for event in events:
        if event.get("partial"):  # ADK repeats streamed chunks in a final aggregated event
            continue
        content = event.get("content") or {}
        event_text = []
        for part in content.get("parts") or []:
            if part.get("thought"):
                continue
            if (call := _get(part, "function_call", "functionCall")) is not None:
                key = call.get("id") or f"call-{len(order)}"
                calls[key] = {"id": key, "name": call.get("name"), "args": call.get("args") or {}, "output": None}
                order.append(key)
            elif (response := _get(part, "function_response", "functionResponse")) is not None:
                key = response.get("id") or next((k for k in reversed(order) if calls[k]["name"] == response.get("name")
                                                  and calls[k]["output"] is None), None)
                if key is None:
                    key = f"call-{len(order)}"
                    calls[key] = {"id": key, "name": response.get("name"), "args": {}, "output": None}
                    order.append(key)
                calls[key]["output"] = response.get("response")
            elif part.get("text") and content.get("role", "model") == "model":
                event_text.append(part["text"])
        if event_text:
            texts.extend(event_text)
            final = "".join(event_text)
        for key in ("grounding_metadata", "groundingMetadata", "citation_metadata", "citationMetadata"):
            if event.get(key):
                citations.append(event[key])
    for call in calls.values():
        output = call["output"]
        if isinstance(output, dict):
            for key in ("citations", "sources"):
                if isinstance(output.get(key), list):
                    citations.extend(output[key])
    # The answer is the last model event that carried text.
    return {"text": final, "all_text": "\n".join(texts), "tool_calls": [calls[k] for k in order],
            "citations": citations, "events": events}


class AgentEngineClient:
    def __init__(self, config: dict[str, Any] | None = None, engine: str | None = None,
                 user_id: str = "gcp-eval", http=None):
        self.config = config or load_config()
        self.resource = engine_resource(self.config, engine)
        self.location = self.resource.split("/")[3]
        self.user_id = user_id
        self.http = http or session()

    @property
    def base(self) -> str:
        return f"https://{self.location}-aiplatform.googleapis.com/v1/{self.resource}"

    def create_session(self) -> str:
        response = self.http.post(f"{self.base}:query",
                                  json={"class_method": "async_create_session", "input": {"user_id": self.user_id}})
        if not response.ok:
            raise RuntimeError(f"create session -> {response.status_code}: {response.text[:2000]}")
        output = response.json().get("output") or {}
        return output["id"]

    def ask(self, prompt: str, session_id: str | None = None) -> dict[str, Any]:
        session_id = session_id or self.create_session()
        body = {"class_method": "async_stream_query",
                "input": {"user_id": self.user_id, "session_id": session_id, "message": prompt}}
        with self.http.post(f"{self.base}:streamQuery", params={"alt": "sse"}, json=body, stream=True) as response:
            if not response.ok:
                raise RuntimeError(f"streamQuery -> {response.status_code}: {response.text[:2000]}")
            result = collapse(iter_events(response.iter_lines()))
        result["session_id"] = session_id
        return result


def new_session_id() -> str:
    return str(uuid.uuid4())


def as_judged_output(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Render a result in the Responses-style item list the Databricks/Foundry judges saw."""
    items: list[dict[str, Any]] = []
    for call in result["tool_calls"]:
        items.append({"type": "function_call", "call_id": call["id"], "name": call["name"],
                      "arguments": json.dumps(call["args"], ensure_ascii=False, default=str)})
        output = call["output"]
        items.append({"type": "function_call_output", "call_id": call["id"],
                      "output": output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)})
    items.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": result["text"]}]})
    return items
