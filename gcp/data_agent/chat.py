"""Ask the hotel Conversational Analytics data agent a question.

    python -m gcp.data_agent.chat "What is the official property name for HTL-004?"
    python -m gcp.data_agent.chat --conversation demo-1 "..."   # stateful (managed conversation)
    python -m gcp.data_agent.chat --json "..."                  # print the parsed result as JSON

Stateless chat uses dataAgentContext; --conversation creates (if needed) and uses a managed
conversation via conversationReference. Both are documented chat modes.
"""

from __future__ import annotations

import argparse
import json
from typing import Any, Iterable, Iterator

from gcp.data_agent.common import DEFAULT_AGENT_ID, agent_name, load_config, parent, session, url

SERVER_TIMEOUT_SECONDS = "300"


def chat_payload(config: dict[str, Any], question: str, agent_id: str = DEFAULT_AGENT_ID,
                 conversation_id: str | None = None, context_version: str | None = None) -> dict[str, Any]:
    agent_context: dict[str, Any] = {"dataAgent": agent_name(config, agent_id)}
    if context_version:
        agent_context["contextVersion"] = context_version
    payload: dict[str, Any] = {"parent": parent(config), "messages": [{"userMessage": {"text": question}}]}
    if conversation_id:
        payload["conversationReference"] = {
            "conversation": f"{parent(config)}/conversations/{conversation_id}",
            "dataAgentContext": agent_context,
        }
    else:
        payload["dataAgentContext"] = agent_context
    return payload


def iter_messages(lines: Iterable[bytes | str]) -> Iterator[dict[str, Any]]:
    """Parse the streamed JSON array of Message objects into individual messages.

    The stream is one JSON array whose elements arrive across many lines; accumulate lines until
    the buffer is a complete JSON object (same approach as the documented get_stream helper).
    """
    buffer = ""
    for raw in lines:
        line = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        stripped = line.strip()
        if not stripped:
            continue
        if not buffer:
            stripped = stripped.lstrip("[").lstrip(",").lstrip()
            if not stripped:
                continue
        buffer += stripped if not buffer else "\n" + stripped
        candidate = buffer.rstrip().rstrip("]").rstrip().rstrip(",")
        try:
            message = json.loads(candidate)
        except json.JSONDecodeError:
            try:  # several complete elements on one line
                message = json.loads(f"[{candidate}]")
            except json.JSONDecodeError:
                continue
        buffer = ""
        if isinstance(message, list):
            yield from message
        else:
            yield message


def summarize(messages: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Collapse a message stream into final text, generated SQL, result rows, and errors."""
    final, other_text, thoughts, sql, rows, schemas, errors, raw = [], [], [], [], [], [], [], []
    for message in messages:
        raw.append(message)
        if "error" in message:
            errors.append(message["error"])
            continue
        system = message.get("systemMessage") or {}
        if text := system.get("text"):
            joined = "".join(text.get("parts", []))
            kind = text.get("textType", "")
            (final if kind == "FINAL_RESPONSE" else thoughts if kind in {"THOUGHT", "PROGRESS"} else other_text).append(joined)
        if data := system.get("data"):
            if data.get("generatedSql"):
                sql.append(data["generatedSql"])
            if result := data.get("result"):
                rows.extend(result.get("data", []))
                schemas.append(result.get("schema", {}))
        if system.get("schema"):
            schemas.append(system["schema"])
    text = "\n".join(final or other_text)
    return {"text": text, "generated_sql": sql, "rows": rows, "thoughts": thoughts,
            "errors": errors, "query_executed": bool(sql) and bool(rows or schemas), "messages": raw}


def answer_text(result: dict[str, Any]) -> str:
    """Final text plus rendered result rows: what term matching inspects (as verify_genie did)."""
    lines = [result["text"]]
    for row in result["rows"]:
        lines.append(" | ".join("" if v is None else str(v) for v in (row.values() if isinstance(row, dict) else row)))
    return "\n".join(line for line in lines if line)


def ensure_conversation(config: dict[str, Any], conversation_id: str, agent_id: str = DEFAULT_AGENT_ID, http=None) -> None:
    http = http or session()
    name = f"{parent(config)}/conversations/{conversation_id}"
    if http.get(url(config, name)).status_code == 200:
        return
    response = http.post(url(config, f"{parent(config)}/conversations"), params={"conversationId": conversation_id},
                         json={"agents": [agent_name(config, agent_id)], "name": name})
    if not response.ok:
        raise RuntimeError(f"Create conversation -> {response.status_code}: {response.text[:2000]}")


def ask(question: str, *, config: dict[str, Any] | None = None, agent_id: str = DEFAULT_AGENT_ID,
        conversation_id: str | None = None, http=None) -> dict[str, Any]:
    config = config or load_config()
    http = http or session()
    if conversation_id:
        ensure_conversation(config, conversation_id, agent_id, http)
    payload = chat_payload(config, question, agent_id, conversation_id)
    with http.post(url(config, f"{parent(config)}:chat"), json=payload, stream=True,
                   headers={"x-server-timeout": SERVER_TIMEOUT_SECONDS}) as response:
        if not response.ok:
            raise RuntimeError(f"chat -> {response.status_code}: {response.text[:4000]}")
        return summarize(iter_messages(response.iter_lines()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question")
    parser.add_argument("--agent-id", default=DEFAULT_AGENT_ID)
    parser.add_argument("--conversation", help="Managed conversation ID for stateful multi-turn chat")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Print the chat request without sending it")
    args = parser.parse_args(argv)
    config = load_config()
    if args.dry_run:
        print(json.dumps({"url": url(config, f"{parent(config)}:chat"),
                          "json": chat_payload(config, args.question, args.agent_id, args.conversation)}, indent=2))
        return 0
    result = ask(args.question, config=config, agent_id=args.agent_id, conversation_id=args.conversation)
    if args.json:
        print(json.dumps({k: v for k, v in result.items() if k != "messages"}, indent=2, default=str))
    else:
        print(answer_text(result))
        for sql in result["generated_sql"]:
            print(f"\n-- generated SQL\n{sql}")
        for error in result["errors"]:
            print(f"\nERROR: {json.dumps(error)}")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
