"""Run the hotel guest agent locally (in-process ADK runner; real Gemini and backends).

    gcp/.venv/bin/python gcp/agent/run_local.py "What time is check-in at Hotel Seattle Waterfront?"
    gcp/.venv/bin/python gcp/agent/run_local.py --state '{"user_upn":"a@contoso.com","tenant_id":"..."}' "..."

Requires Application Default Credentials and a billing-enabled project.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent
sys.path[:0] = [str(AGENT_DIR), str(AGENT_DIR.parent / "knowledge"), str(AGENT_DIR.parents[1])]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("prompt", nargs="+")
    parser.add_argument("--session-id", default=f"local-{uuid.uuid4()}")
    parser.add_argument("--state", default="{}", help="Initial session state JSON (identity claims).")
    args = parser.parse_args()
    from hotel_guest_agent.eval_api import ask

    state = json.loads(args.state)
    for prompt in args.prompt:
        print(json.dumps(ask(prompt, args.session_id, state), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
