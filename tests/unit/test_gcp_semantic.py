"""Offline tests for the GCP semantic layer (views, measure catalog, reconciliation, report spec)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gcp" / "semantic"))
sys.path.insert(0, str(ROOT / "gcp" / "report"))

import report  # noqa: E402
import semantic  # noqa: E402

CFG = semantic.load_config(ROOT / "gcp" / "config.example.json")
VALUES = semantic.template_values(CFG)
TMDL_DIR = ROOT / "fabric" / "semantic-model" / "definition" / "tables"


def tmdl_measures() -> set[str]:
    names = set()
    for path in TMDL_DIR.glob("*.tmdl"):
        for m in re.finditer(r"^\s*measure\s+(?:'([^']+)'|(\S+))\s*=", path.read_text(), re.M):
            names.add(m.group(1) or m.group(2))
    return names


def test_render_rejects_unknown_placeholder():
    assert semantic.render("`{{project}}.{{sem}}.v`", VALUES) == "`your-gcp-project-id.hotel_semantic.v`"
    with pytest.raises(KeyError):
        semantic.render("{{nope}}", VALUES)


def test_fabric_measures_match_tmdl():
    fabric = {m["name"] for m in semantic.load_measures() if m["fabric_measure"]}
    assert len(fabric) == 21
    assert fabric == tmdl_measures()


def test_blank_measures_are_null_with_blank_reference():
    by_id = {m["id"]: m for m in semantic.load_measures()}
    for mid in ("fb_revenue", "trevpar"):
        assert "NULL" in by_id[mid]["sql"]
        assert by_id[mid]["reference"]["value"] is None


def test_all_statements_render_every_view_and_measure():
    statements = dict(semantic.all_statements(CFG))
    sql = "\n".join(statements.values())
    assert "{{" not in sql
    views = {m["view"] for m in semantic.load_measures()}
    for view in views:
        assert f"VIEW `your-gcp-project-id.hotel_semantic.{view}`" in sql
    fn = semantic.measure_function_sql(semantic.load_measures(), VALUES)
    for m in semantic.load_measures():
        assert f"'{m['id']}'" in fn


def test_reconcile_status_logic():
    measures = [
        {"id": "a", "name": "A", "fabric_measure": True, "reference": {"value": 1.0, "abs_tolerance": 0.01}},
        {"id": "b", "name": "B", "fabric_measure": True, "reference": {"value": 1.0, "abs_tolerance": 0.01}},
        {"id": "c", "name": "C", "fabric_measure": True, "reference": {"value": None, "abs_tolerance": 0}},
        {"id": "d", "name": "D", "fabric_measure": True, "reference": None},
        {"id": "e", "name": "E", "fabric_measure": True, "reference": None},
    ]
    rows = semantic.reconcile_rows(measures, {"a": "1.005", "b": 1.2, "c": None, "d": 5, "e": 5},
                                   {"d": 5.0, "e": 6.0})
    assert [r.status for r in rows] == ["PASS", "FAIL", "PASS", "NO REFERENCE (self-check pass)",
                                        "SELF-CHECK FAIL"]
    assert "BLANK" in semantic.rows_to_markdown(rows)


def test_bq_query_surfaces_errors_and_parses_json():
    calls = []

    def runner(args, stdin):
        calls.append((args, stdin))
        ok = "--dry_run" not in args
        return subprocess.CompletedProcess(args, 0 if ok else 1, '[{"x": "1"}]' if ok else "",
                                           "" if ok else "billingNotEnabled")

    assert semantic.bq_query(CFG, "SELECT 1", runner) == [{"x": "1"}]
    assert calls[0][1] == "SELECT 1" and "--project_id=your-gcp-project-id" in calls[0][0]
    with pytest.raises(RuntimeError, match="billingNotEnabled"):
        semantic.bq_query(CFG, "SELECT 1", runner, dry_run=True)


def test_report_spec_has_19_valid_visuals():
    spec = report.load_spec()
    assert [len(p["visuals"]) for p in spec["pages"]] == [9, 10]
    assert report.validate(spec) == []
    fabric = {p.name for p in (ROOT / "fabric" / "report" / "definition" / "pages").glob("*/visuals/*")}
    assert {v["id"] for p in spec["pages"] for v in p["visuals"]} == fabric


def test_report_linking_url_has_one_bigquery_source_per_view():
    url = report.linking_url(report.load_spec(), CFG)
    assert url.startswith("https://datastudio.google.com/reporting/create?")
    assert url.count("connector=bigQuery") == 7
    assert "{{" not in url and "%7B%7B" not in url
