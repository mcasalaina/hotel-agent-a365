"""Thin client for the Conversational Analytics data agent built in gcp/data_agent/.

The interface the agent depends on is `DataAgentClient.ask(question) -> str`. The default
runner delegates to `gcp.data_agent.chat.ask`, which posts to
`{endpoint}/v1/projects/P/locations/L:chat` with `dataAgentContext.dataAgent` and parses the
streamed Message objects (FINAL_RESPONSE text, generated SQL, result rows, errors).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

DataAgentRunner = Callable[[str], dict[str, Any]]


def default_runner(config: dict[str, Any]) -> DataAgentRunner:
    def run(question: str) -> dict[str, Any]:
        from gcp.data_agent.chat import ask

        return ask(question, config=config)

    return run


class DataAgentError(RuntimeError):
    pass


class DataAgentClient:
    def __init__(self, runner: DataAgentRunner) -> None:
        self._runner = runner

    def ask(self, question: str) -> str:
        result = self._runner(question)
        if result.get("errors"):
            raise DataAgentError(f"Data agent query failed: {json.dumps(result['errors'])[:2000]}")
        text = str(result.get("text") or "").strip()
        rows = result.get("rows") or []
        if not text and not rows:
            raise DataAgentError("Data agent returned no evidence")
        if not rows:
            return text
        return json.dumps(
            {"answer": text, "rows": rows[:200], "row_count": len(rows)},
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        )
