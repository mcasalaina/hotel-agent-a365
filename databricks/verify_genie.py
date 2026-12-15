"""Run the Fabric isolation questions against a deployed Genie Agent."""

import argparse
import json
import re
import time

from build_genie import GATES
from workspace import Workspace

TRAVERSALS = [
    {
        "name": "family-reservation-no-stay",
        "question": (
            "For reservation RES-FAMILY-2026, follow the recorded guest, stay, maintenance "
            "request, and work order links. If a link is missing, say so and do not "
            "substitute records from another reservation."
        ),
        "expectedTerms": ["RES-FAMILY-2026", "GST-000001"],
    },
    {
        "name": "in-stay-maintenance",
        "question": "Trace RES-INSTAY from the guest through the exact linked stay, maintenance request and work order. Include all record IDs.",
        "expectedTerms": ["RES-INSTAY", "GST-000006", "STY-0000002", "MR-HVAC", "WO-HVAC"],
    },
]


def ask(workspace: Workspace, agent: str, prompt: str) -> tuple[str, bool]:
    space = f"/api/2.0/genie/spaces/{agent}"
    conversations = f"{space}/conversations"
    started = workspace.request("POST", f"{space}/start-conversation", {"content": prompt})
    conversation = started["conversation"]["id"]
    message = started["message"]["id"]
    resource = f"{conversations}/{conversation}/messages/{message}"
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        result = workspace.request("GET", resource)
        if result["status"] in {"FAILED", "CANCELLED"}:
            raise RuntimeError(f"Genie message {message} ended as {result['status']}.")
        if result["status"] == "COMPLETED":
            break
        time.sleep(3)
    else:
        raise TimeoutError(f"Genie message {message} is still running.")

    answer, executed = [], False
    for attachment in result.get("attachments", []):
        if text := attachment.get("text", {}).get("content"):
            answer.append(text)
        if attachment.get("query"):
            query_result = workspace.request("GET", f"{resource}/attachments/{attachment['attachment_id']}/query-result")
            statement = query_result["statement_response"]
            if statement.get("status", {}).get("state") == "SUCCEEDED":
                executed = True
                answer.extend(
                    " | ".join("" if value is None else str(value) for value in row)
                    for row in statement.get("result", {}).get("data_array", [])
                )
    return "\n".join(answer), executed


def missing_terms(answer: str, terms: list[str]) -> list[str]:
    normal = re.sub(r"(?<=\d),(?=\d)", "", answer.casefold())
    return [
        term for term in terms
        if not re.search(rf"(?<!\w){re.escape(term.casefold().replace(',', ''))}(?!\w)", normal)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("subscription")
    parser.add_argument("agent")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{32}", args.agent):
        parser.error("Expected a 32-character Genie Agent ID.")
    workspace = Workspace(args.host, args.subscription)
    checks = json.loads(GATES.read_text(encoding="utf-8"))["isolationChecks"] + TRAVERSALS
    passed = True
    for check in checks:
        answer, executed = ask(workspace, args.agent, check["question"])
        missing = missing_terms(answer, check["expectedTerms"])
        if check["name"] == "family-reservation-no-stay" and (
            re.search(r"\b(?:STY-\w+|MR-HVAC|WO-HVAC)\b", answer, re.IGNORECASE)
            or not re.search(r"\b(?:no|missing|not|doesn't|doesn’t)\b.{0,50}\bstay\b", answer, re.IGNORECASE)
        ):
            missing.append("explicitly report no linked stay")
        passed = passed and executed and not missing
        print(json.dumps({"check": check["name"], "queryExecuted": executed, "missingTerms": missing, "answer": answer[:1500]}), flush=True)
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
