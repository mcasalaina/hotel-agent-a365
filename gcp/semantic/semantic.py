#!/usr/bin/env python3
"""BigQuery semantic layer for the hotel estate (GCP analog of the Fabric semantic model).

Subcommands:
  render     write rendered SQL (views + measure function) to gcp/semantic/build/
  apply      create the semantic dataset if needed, then create/replace the views
  reconcile  compute every measure (no filters) and compare with reference values

All names come from gcp/config.json; nothing project-specific is hardcoded.
Uses the bq CLI (stdlib only) so it runs in the BigQuery sandbox without extra packages.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

HERE = Path(__file__).resolve().parent
GCP_DIR = HERE.parent
DEFAULT_CONFIG = GCP_DIR / "config.json"
VIEWS_DIR = HERE / "sql" / "views"
MEASURES_FILE = HERE / "measures.json"
BUILD_DIR = HERE / "build"
RESULTS_DIR = HERE / "results"

PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
MEASURE_FUNCTION = "hotel_measures"
MEASURE_VIEW = "hotel_measure_values"


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    cfg = json.loads(Path(path).read_text())
    for key in ("project_id", "bigquery_location", "datasets"):
        if key not in cfg:
            raise ValueError(f"config is missing '{key}'")
    for key in ("operations", "guest_services", "semantic"):
        if key not in cfg["datasets"]:
            raise ValueError(f"config.datasets is missing '{key}'")
    return cfg


def template_values(cfg: dict[str, Any]) -> dict[str, str]:
    ds = cfg["datasets"]
    return {
        "project": cfg["project_id"],
        "ops": ds["operations"],
        "svc": ds["guest_services"],
        "sem": ds["semantic"],
        "graph": cfg.get("graph", "hotel_graph"),
        "location": cfg["bigquery_location"],
    }


def render(text: str, values: dict[str, str]) -> str:
    """Replace {{name}} placeholders; fail on any unknown placeholder."""
    def sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise KeyError(f"unknown template placeholder {{{{{key}}}}}")
        return values[key]
    return PLACEHOLDER.sub(sub, text)


def load_measures(path: Path = MEASURES_FILE) -> list[dict[str, Any]]:
    return json.loads(Path(path).read_text())["measures"]


def view_statements(values: dict[str, str]) -> list[tuple[str, str]]:
    return [(p.stem, render(p.read_text(), values)) for p in sorted(VIEWS_DIR.glob("*.sql"))]


def _sql_str(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def measure_function_sql(measures: Sequence[dict[str, Any]], values: dict[str, str]) -> str:
    """Table function returning one row per measure for an optional date range / property.

    Each view family is filtered independently on property_id and service_date, which is
    how the Fabric model's shared Property and Date dimensions filter its fact tables.
    """
    by_view: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for ordinal, m in enumerate(measures, start=1):
        by_view.setdefault(m["view"], []).append((ordinal, m))
    branches = []
    for view, items in by_view.items():
        structs = ",\n      ".join(
            f"STRUCT({ordinal} AS ordinal, {_sql_str(m['id'])} AS measure_id, "
            f"{_sql_str(m['name'])} AS measure_name, CAST({m['sql']} AS FLOAT64) AS value)"
            for ordinal, m in items
        )
        branches.append(
            f"  SELECT x.* FROM (\n    SELECT [\n      {structs}\n    ] AS measures\n"
            f"    FROM `{values['project']}.{values['sem']}.{view}`\n"
            "    WHERE (start_date IS NULL OR service_date >= start_date)\n"
            "      AND (end_date IS NULL OR service_date <= end_date)\n"
            "      AND (property_filter IS NULL OR property_id = property_filter)\n"
            "  ), UNNEST(measures) AS x"
        )
    body = "\n  UNION ALL\n".join(branches)
    return (
        f"CREATE OR REPLACE TABLE FUNCTION `{values['project']}.{values['sem']}.{MEASURE_FUNCTION}`"
        "(start_date DATE, end_date DATE, property_filter STRING)\n"
        "OPTIONS (description = \"All hotel semantic measures (21 Fabric DAX measures plus Future "
        "Bookings and Booked Revenue) for an optional service-date range and property. NULL "
        "arguments mean no filter. Currency amounts are raw sums across property currencies, "
        "not USD.\")\nAS (\n" + body + "\n)"
    )


def measure_view_sql(values: dict[str, str]) -> str:
    fq = f"{values['project']}.{values['sem']}"
    return (
        f"CREATE OR REPLACE VIEW `{fq}.{MEASURE_VIEW}`\n"
        "OPTIONS (description = \"Chain-level value of every hotel measure with no filters "
        "(reference filters for parity).\")\nAS\n"
        f"SELECT * FROM `{fq}.{MEASURE_FUNCTION}`(CAST(NULL AS DATE), CAST(NULL AS DATE), "
        "CAST(NULL AS STRING))"
    )


def all_statements(cfg: dict[str, Any]) -> list[tuple[str, str]]:
    values = template_values(cfg)
    stmts = view_statements(values)
    stmts.append(("07_" + MEASURE_FUNCTION, measure_function_sql(load_measures(), values)))
    stmts.append(("08_" + MEASURE_VIEW, measure_view_sql(values)))
    return stmts


def independent_check_sql(measures: Sequence[dict[str, Any]], values: dict[str, str]) -> str:
    """One row of scalar subqueries computed straight from the aggregate tables."""
    fq = {"svc": f"{values['project']}.{values['svc']}"}
    cols = []
    for m in measures:
        if m.get("independent_sql"):
            inner = m["independent_sql"].replace("`{svc}.", f"`{fq['svc']}.")
            cols.append(f"  CAST(({inner}) AS FLOAT64) AS {m['id']}")
    return "SELECT\n" + ",\n".join(cols)


# ---------------------------------------------------------------- reconciliation

@dataclass
class Row:
    measure: str
    fabric_measure: bool
    reference: float | None
    tolerance: float | None
    gcp: float | None
    independent: float | None

    @property
    def diff(self) -> float | None:
        if self.reference is None or self.gcp is None:
            return None
        return self.gcp - self.reference

    @property
    def status(self) -> str:
        if self.reference is None and self.tolerance is not None:
            # Reference is intentionally BLANK()/NULL.
            return "PASS" if self.gcp is None else "FAIL"
        if self.reference is None:
            if self.independent is None or self.gcp is None:
                return "NO REFERENCE"
            close = math.isclose(self.gcp, self.independent, rel_tol=1e-9, abs_tol=1e-9)
            return "NO REFERENCE (self-check pass)" if close else "SELF-CHECK FAIL"
        if self.gcp is None:
            return "FAIL"
        return "PASS" if abs(self.gcp - self.reference) <= (self.tolerance or 0) + 1e-9 else "FAIL"


def _num(v: Any) -> float | None:
    return None if v is None else float(v)


def reconcile_rows(measures: Sequence[dict[str, Any]], gcp_values: dict[str, Any],
                   independent: dict[str, Any]) -> list[Row]:
    rows = []
    for m in measures:
        ref = m.get("reference")
        rows.append(Row(
            measure=m["name"],
            fabric_measure=bool(m["fabric_measure"]),
            reference=None if ref is None else _num(ref.get("value")),
            tolerance=None if ref is None else float(ref.get("abs_tolerance", 0)),
            gcp=_num(gcp_values.get(m["id"])),
            independent=_num(independent.get(m["id"])),
        ))
    return rows


def _fmt(v: float | None) -> str:
    if v is None:
        return "NULL"
    if float(v).is_integer():
        return f"{v:,.0f}"
    return f"{v:,.6f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.2f}"


def rows_to_markdown(rows: Sequence[Row]) -> str:
    out = ["| Measure | Fabric measure | Reference | GCP value | Diff | Result |",
           "|---|---|---|---|---|---|"]
    for r in rows:
        ref = "BLANK" if r.reference is None and r.tolerance is not None else (
            "none published" if r.reference is None else _fmt(r.reference))
        diff = "" if r.diff is None else _fmt(r.diff)
        out.append(f"| {r.measure} | {'yes' if r.fabric_measure else 'no (Databricks)'} | "
                   f"{ref} | {_fmt(r.gcp)} | {diff} | {r.status} |")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- bq execution

Runner = Callable[[list[str], str | None], subprocess.CompletedProcess]


def default_runner(args: list[str], stdin: str | None) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=stdin, text=True, capture_output=True, check=False)


def bq_base(cfg: dict[str, Any]) -> list[str]:
    return ["bq", f"--project_id={cfg['project_id']}", f"--location={cfg['bigquery_location']}"]


def bq_query(cfg: dict[str, Any], sql: str, runner: Runner = default_runner,
             dry_run: bool = False) -> list[dict[str, Any]]:
    args = bq_base(cfg) + ["query", "--use_legacy_sql=false", "--format=json",
                           "--max_rows=100000"]
    if dry_run:
        args.append("--dry_run")
    result = runner(args, sql)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "") + (result.stdout or ""))
    if dry_run:
        return []
    text = result.stdout.strip()
    return json.loads(text) if text.startswith("[") else []


def ensure_dataset(cfg: dict[str, Any], runner: Runner = default_runner) -> str:
    sem = cfg["datasets"]["semantic"]
    show = runner(bq_base(cfg) + ["show", "--format=none", f"{cfg['project_id']}:{sem}"], None)
    if show.returncode == 0:
        return "exists"
    made = runner(bq_base(cfg) + ["mk", "--dataset",
                                  "--description=Hotel semantic layer: measure views, measure "
                                  "function and property graph (synthetic data).",
                                  f"{cfg['project_id']}:{sem}"], None)
    if made.returncode != 0:
        raise RuntimeError(made.stderr + made.stdout)
    return "created"


def cmd_render(cfg: dict[str, Any], out_dir: Path = BUILD_DIR) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, sql in all_statements(cfg):
        path = out_dir / f"{name}.sql"
        path.write_text(sql + "\n")
        paths.append(path)
    return paths


def cmd_apply(cfg: dict[str, Any], dry_run: bool, runner: Runner = default_runner) -> int:
    if not dry_run:
        print(f"dataset {cfg['datasets']['semantic']}: {ensure_dataset(cfg, runner)}")
    failures = 0
    for name, sql in all_statements(cfg):
        try:
            bq_query(cfg, sql, runner, dry_run=dry_run)
            print(f"{'dry-run ok' if dry_run else 'applied'}: {name}")
        except RuntimeError as exc:
            failures += 1
            print(f"FAILED: {name}\n{exc}", file=sys.stderr)
    return 1 if failures else 0


def cmd_reconcile(cfg: dict[str, Any], runner: Runner = default_runner,
                  out_dir: Path = RESULTS_DIR) -> int:
    values = template_values(cfg)
    measures = load_measures()
    gcp_rows = bq_query(
        cfg, f"SELECT measure_id, value FROM `{values['project']}.{values['sem']}.{MEASURE_VIEW}`",
        runner)
    gcp_values = {r["measure_id"]: r["value"] for r in gcp_rows}
    indep_rows = bq_query(cfg, independent_check_sql(measures, values), runner)
    independent = indep_rows[0] if indep_rows else {}
    rows = reconcile_rows(measures, gcp_values, independent)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "reconciliation.json").write_text(json.dumps(
        [dict(r.__dict__, diff=r.diff, status=r.status) for r in rows], indent=2) + "\n")
    md = rows_to_markdown(rows)
    (out_dir / "reconciliation.md").write_text(
        "# Measure reconciliation (no filters, chain level)\n\n" + md)
    print(md)
    return 1 if any(r.status in ("FAIL", "SELF-CHECK FAIL") for r in rows) else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("render")
    apply_p = sub.add_parser("apply")
    apply_p.add_argument("--dry-run", action="store_true",
                         help="validate each statement with bq --dry_run; create nothing")
    sub.add_parser("reconcile")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    if args.command == "render":
        for p in cmd_render(cfg):
            print(p.relative_to(GCP_DIR.parent))
        return 0
    if args.command == "apply":
        return cmd_apply(cfg, args.dry_run)
    return cmd_reconcile(cfg)


if __name__ == "__main__":
    sys.exit(main())
