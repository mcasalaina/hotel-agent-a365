"""Dry-run (or run) every verified example query in the data agent spec with ``bq``.

    python -m gcp.data_agent.validate_examples            # bq --dry_run each exampleQuery
    python -m gcp.data_agent.validate_examples --run      # execute them (row counts only)
"""

from __future__ import annotations

import argparse
import json

from gcp.data_agent import build_agent
from gcp.data_agent.common import load_config
from gcp.eval.benchmarks import bq_query


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args(argv)
    config = load_config()
    spec = build_agent.build(config)
    failures = 0
    for example in spec["dataAnalyticsAgent"]["publishedContext"]["exampleQueries"]:
        result = bq_query(example["sqlQuery"], config, dry_run=not args.run)
        failures += not result["ok"]
        line = {"question": example["naturalLanguageQuestion"][:90], "ok": result["ok"]}
        if args.run and result["ok"]:
            line["rows"] = len(result["rows"])
        if not result["ok"]:
            line["error"] = (result.get("stdout") or result["stderr"]).replace("\n", "").replace(config["project_id"], "PROJECT_ID")[:300]
        print(json.dumps(line), flush=True)
    total = len(spec["dataAnalyticsAgent"]["publishedContext"]["exampleQueries"])
    print(json.dumps({"total": total, "ok": total - failures, "failed": failures}))
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
