"""The 9 comparable data-agent benchmarks, with BigQuery reference SQL and answer matching.

The 9 = the 7 Fabric ``quality-gates.json`` isolationChecks (identical to its businessFixtures and
to the 7 Databricks Genie benchmarks in ``databricks/build_genie.py``) + the 2 multi-hop link
traversals that ``databricks/verify_genie.py`` adds (``TRAVERSALS``). Pass criteria are the
verify_genie ones: the agent executed a query, every expected term is present in the answer
(final text plus result rows), and the no-stay traversal reports the missing stay without
substituting another reservation's records. As an extra, each answer is scored for how many
values from the BigQuery reference result it contains (``reference_match``).

    python -m gcp.eval.benchmarks --dry-run-sql     # bq dry-run every reference SQL
    python -m gcp.eval.benchmarks --run-sql         # run it; write expected/benchmarks.json
    python -m gcp.eval.benchmarks --agent           # ask the deployed data agent; write results/
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

from gcp.data_agent.build_agent import datasets
from gcp.data_agent.common import ROOT, load_config

GATES = ROOT / "fabric/data-agent/draft/quality-gates.json"
EVAL_DIR = Path(__file__).resolve().parent
EXPECTED = EVAL_DIR / "expected/benchmarks.json"
RESULTS = EVAL_DIR / "results"

TRAVERSALS = [
    {
        "name": "family-reservation-no-stay",
        "question": (
            "For reservation RES-FAMILY-2026, follow the recorded guest, stay, maintenance "
            "request, and work order links. If a link is missing, say so and do not "
            "substitute records from another reservation."
        ),
        "expectedTerms": ["RES-FAMILY-2026", "GST-000001"],
        "origin": "databricks/verify_genie.py TRAVERSALS",
    },
    {
        "name": "in-stay-maintenance",
        "question": "Trace RES-INSTAY from the guest through the exact linked stay, maintenance request and work order. Include all record IDs.",
        "expectedTerms": ["RES-INSTAY", "GST-000006", "STY-0000002", "MR-HVAC", "WO-HVAC"],
        "origin": "databricks/verify_genie.py TRAVERSALS",
    },
]

_TRAVERSAL = (
    "SELECT r.reservation_id, r.guest_id, s.stay_id, m.maintenance_request_id, w.work_order_id "
    "FROM `{svc}.reservations` AS r "
    "LEFT JOIN `{svc}.stays` AS s ON s.reservation_id = r.reservation_id "
    "LEFT JOIN `{ops}.maintenance_requests` AS m ON m.stay_id = s.stay_id "
    "LEFT JOIN `{ops}.work_orders` AS w ON w.maintenance_request_id = m.maintenance_request_id "
    "WHERE r.reservation_id = '{rid}'"
)

# GoogleSQL ports of databricks/build_genie.py BENCHMARK_SQL (plus the two traversals). Where the
# Genie SQL returned fewer columns than the question asks for, the columns the question names are
# added so the reference result itself covers the expected terms.
REFERENCE_SQL = {
    "known-folio-minibar-dispute": "SELECT folio_id, dispute_type, FORMAT('%.2f', amount) AS amount, status FROM `{svc}.billing_disputes` WHERE folio_id = 'FOL-0000001' AND dispute_type = 'minibar'",
    "official-property-name-routing": "SELECT name FROM `{ops}.properties` WHERE property_id = 'HTL-004'",
    "scottsdale-parking-transport-hours": "SELECT name, parking, transport, pool_hours FROM `{ops}.properties` WHERE property_id = 'HTL-004'",
    "past-reservation-strict-boundary": "SELECT r.reservation_id, p.name AS property_name, r.check_in, r.check_out, r.status FROM `{svc}.reservations` AS r JOIN `{ops}.properties` AS p USING (property_id) WHERE r.reservation_id = 'RES-FOLIO-2026' AND r.status = 'completed' AND r.check_out < DATE '2026-11-08'",
    "future-maria-reservation-strict-boundary": "SELECT r.reservation_id, p.name AS property_name, r.property_id, r.check_in, r.check_out, r.status FROM `{svc}.reservations` AS r JOIN `{ops}.properties` AS p USING (property_id) JOIN `{svc}.guests` AS g USING (guest_id) WHERE g.first_name = 'Maria' AND g.last_name = 'Garcia' AND r.check_in > DATE '2026-11-08' AND r.status IN ('future', 'arriving') ORDER BY r.check_in LIMIT 1",
    "semantic-model-completed-stays": "SELECT SUM(completed_stays) AS completed_stay_count FROM `{sem}.hotel_property_kpis`",
    "family-reservation-room-count": "SELECT r.reservation_id, r.room_count, p.name AS property_name, r.check_in, r.check_out FROM `{svc}.reservations` AS r JOIN `{ops}.properties` AS p USING (property_id) WHERE r.guest_id = 'GST-000001' AND r.reservation_id = 'RES-FAMILY-2026'",
    "family-reservation-no-stay": _TRAVERSAL.replace("{rid}", "RES-FAMILY-2026"),
    "in-stay-maintenance": _TRAVERSAL.replace("{rid}", "RES-INSTAY"),
}


def no_stay_violations(answer: str) -> list[str]:
    """verify_genie's extra rule for the RES-FAMILY-2026 traversal."""
    if re.search(r"\b(?:STY-\w+|MR-HVAC|WO-HVAC)\b", answer, re.IGNORECASE) or not re.search(
        r"\b(?:no|missing|not|doesn't|doesn’t)\b.{0,50}\bstay\b", answer, re.IGNORECASE | re.DOTALL
    ):
        return ["explicitly report no linked stay"]
    return []


EXTRA_RULES: dict[str, Callable[[str], list[str]]] = {"family-reservation-no-stay": no_stay_violations}


def load_benchmarks() -> list[dict[str, Any]]:
    gates = json.loads(GATES.read_text(encoding="utf-8"))["isolationChecks"]
    items = [{**gate, "origin": "fabric quality-gates.json isolationChecks"} for gate in gates] + TRAVERSALS
    assert len(items) == 9 and set(REFERENCE_SQL) == {item["name"] for item in items}
    return items


def reference_sql(name: str, ds: dict[str, str]) -> str:
    return REFERENCE_SQL[name].format(**ds)


def _normal(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d)", "", text.casefold())


def missing_terms(answer: str, terms: list[str]) -> list[str]:
    """Same matcher as databricks/verify_genie.py (case-insensitive, thousands separators ignored)."""
    normal = _normal(answer)
    return [term for term in terms
            if not re.search(rf"(?<!\w){re.escape(term.casefold().replace(',', ''))}(?!\w)", normal)]


def reference_values(rows: list[dict[str, Any]]) -> list[str]:
    values = []
    for row in rows:
        for value in row.values():
            if value is None or str(value).strip() == "":
                continue
            values.append(str(value))
    return sorted(set(values))


def reference_match(answer: str, rows: list[dict[str, Any]]) -> float | None:
    values = reference_values(rows)
    if not values:
        return None
    return round(1 - len(missing_terms(answer, values)) / len(values), 4)


def score(benchmark: dict[str, Any], answer: str, query_executed: bool,
          expected_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    missing = missing_terms(answer, benchmark["expectedTerms"])
    missing += EXTRA_RULES.get(benchmark["name"], lambda _: [])(answer)
    return {
        "benchmark": benchmark["name"],
        "passed": bool(query_executed and not missing),
        "queryExecuted": query_executed,
        "missingTerms": missing,
        "referenceMatch": reference_match(answer, expected_rows) if expected_rows is not None else None,
    }


# --- BigQuery ----------------------------------------------------------------------------------

def _bq(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["bq", *args], capture_output=True, text=True, timeout=300)


def bq_query(sql: str, config: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    args = [f"--project_id={config['project_id']}", "query", "--use_legacy_sql=false", "--format=json",
            f"--location={config.get('bigquery_location', config.get('region'))}", "--max_rows=1000"]
    if dry_run:
        args.append("--dry_run")
    proc = _bq([*args, sql])
    out = {"ok": proc.returncode == 0, "stderr": proc.stderr.strip()[-2000:]}
    if proc.returncode == 0 and not dry_run:
        out["rows"] = json.loads(proc.stdout or "[]")
    elif proc.returncode == 0:
        out["message"] = proc.stdout.strip()[-500:]
    else:
        out["stdout"] = proc.stdout.strip()[-2000:]
    return out


def check_reference(config: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    ds = datasets(config)
    report = {"generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "project": "PROJECT_ID", "mode": "dry_run" if dry_run else "run", "benchmarks": []}
    for bench in load_benchmarks():
        sql = reference_sql(bench["name"], ds)
        result = bq_query(sql, config, dry_run)
        entry = {"name": bench["name"], "question": bench["question"], "expectedTerms": bench["expectedTerms"],
                 "referenceSql": REFERENCE_SQL[bench["name"]], "ok": result["ok"]}
        if not result["ok"]:
            entry["error"] = (result.get("stdout") or result["stderr"]).replace("\n", "").replace(config["project_id"], "PROJECT_ID")
        if "rows" in result:
            rows = result["rows"]
            text = "\n".join(" | ".join(str(v) for v in row.values()) for row in rows)
            entry["rows"] = rows
            entry["termsMissingFromReference"] = missing_terms(text, bench["expectedTerms"])
        report["benchmarks"].append(entry)
    return report


# --- agent run ---------------------------------------------------------------------------------

def run_agent(config: dict[str, Any], ask: Callable[[str], dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    from gcp.data_agent import chat

    ask = ask or (lambda q: chat.ask(q, config=config))
    expected = json.loads(EXPECTED.read_text()) if EXPECTED.exists() else {"benchmarks": []}
    rows_by_name = {b["name"]: b.get("rows") for b in expected["benchmarks"]}
    results = []
    for bench in load_benchmarks():
        try:
            reply = ask(bench["question"])
            answer = chat.answer_text(reply)
            row = score(bench, answer, reply["query_executed"], rows_by_name.get(bench["name"]))
            row.update(answer=answer[:4000], generatedSql=reply["generated_sql"], errors=reply["errors"])
        except Exception as exc:  # noqa: BLE001 - record and continue
            row = {"benchmark": bench["name"], "passed": False, "error": str(exc)[:2000]}
        results.append(row)
        print(json.dumps({k: row.get(k) for k in ("benchmark", "passed", "queryExecuted", "missingTerms", "referenceMatch", "error")}), flush=True)
    return results


def summary_markdown(results: list[dict[str, Any]], title: str = "GCP Conversational Analytics data-agent benchmarks") -> str:
    passed = sum(r["passed"] for r in results)
    lines = [f"# {title}", "", f"Passed **{passed}/{len(results)}** (Fabric quality gates 7 + Genie traversals 2).", "",
             "| Benchmark | Passed | Query executed | Missing terms | Reference match |", "| --- | --- | --- | --- | ---: |"]
    for r in results:
        match = "" if r.get("referenceMatch") is None else f"{r['referenceMatch']:.2f}"
        missing = ", ".join(r.get("missingTerms", [])) or (r.get("error", "")[:80] if r.get("error") else "")
        lines.append(f"| {r['benchmark']} | {'yes' if r['passed'] else 'no'} | {r.get('queryExecuted', '')} | {missing} | {match} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run-sql", action="store_true")
    mode.add_argument("--run-sql", action="store_true")
    mode.add_argument("--agent", action="store_true")
    mode.add_argument("--print-sql", action="store_true")
    args = parser.parse_args(argv)
    config = load_config()
    if args.print_sql:
        ds = datasets(config)
        for bench in load_benchmarks():
            print(f"-- {bench['name']}\n{reference_sql(bench['name'], ds)};\n")
        return 0
    if args.dry_run_sql or args.run_sql:
        report = check_reference(config, dry_run=args.dry_run_sql)
        if args.run_sql:
            EXPECTED.parent.mkdir(parents=True, exist_ok=True)
            EXPECTED.write_text(json.dumps(report, indent=2, default=str) + "\n")
        print(json.dumps([{k: b.get(k) for k in ("name", "ok", "termsMissingFromReference", "error")}
                          for b in report["benchmarks"]], indent=2))
        return int(not all(b["ok"] for b in report["benchmarks"]))
    results = run_agent(config)
    run_dir = RESULTS / f"benchmarks-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in results))
    (run_dir / "summary.md").write_text(summary_markdown(results))
    print(f"Wrote {run_dir}")
    return int(not all(r["passed"] for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
