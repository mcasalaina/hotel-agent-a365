"""Shared pieces for the GCP agent suites: case loading, cached capture, comparison baselines."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from gcp.data_agent.common import ROOT

EVAL_DIR = Path(__file__).resolve().parent
RESULTS = EVAL_DIR / "results"
RUBRIC = ROOT / "evaluation/hotel-servicing-rubric.json"
RUBRIC_CASES = ROOT / "evaluation/hotel-servicing-customer-interactions.jsonl"
STANDARD_CASES = ROOT / "evaluation/hotel-servicing-classic-interactions.jsonl"

# Reuse the Foundry runners' validation and summaries unchanged so results stay comparable.
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

# Databricks guest agent v3 and Foundry results, from origin/databricks-guest-agent
# docs/databricks-agent-evals.md (judge azure gpt-5.4-mini unless noted).
RUBRIC_BASELINES = [
    {"platform": "Databricks v3", "judge": "gpt-5.4-mini", "scored": 10, "aggregate": 7, "strict": 4, "mean": 0.918},
    {"platform": "Databricks v3", "judge": "qwen35-122b", "scored": 10, "aggregate": 9, "strict": 5, "mean": 0.950},
]
STANDARD_BASELINES = {
    "groundedness": (15, 20), "coherence": (17, 20), "relevance": (20, 20), "fluency": (20, 20),
    "tool_call_accuracy": (12, 16), "tool_selection": (12, 18), "tool_input_accuracy": (11, 9),
    "tool_output_utilization": (11, 20), "tool_call_success": (14, 19), "tool_use_quality": (12, 8),
    "intent_resolution": (17, 20), "task_completion": (20, 18), "task_adherence": (17, 20), "safety": (20, None),
}


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len({c["case_id"] for c in cases}) != len(cases):
        raise ValueError("Evaluation case IDs must be unique")
    return cases


def run_folder(suite: str, output: Path | None = None) -> Path:
    return output or RESULTS / f"{suite}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"


def capture_all(ask: Callable[[str], dict[str, Any]], cases: list[dict[str, Any]], folder: Path,
                workers: int = 3) -> dict[str, dict[str, Any]]:
    """Ask each case once in a fresh session; responses are cached so a run can resume."""

    def one(case: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        path = folder / "responses" / f"{case['case_id']}.json"
        if not path.exists():
            result = ask(case["query"])
            write_json(path, {k: v for k, v in result.items() if k != "events"} | {"event_count": len(result.get("events", []))})
        return case["case_id"], json.loads(path.read_text(encoding="utf-8"))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(pool.map(one, cases))


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows), encoding="utf-8")
