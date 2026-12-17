#!/usr/bin/env python3
"""Render, create and verify the BigQuery property graph for the hotel ontology.

Subcommands:
  render   write rendered DDL, traversal queries and count checks to gcp/graph/build/
  create   run CREATE PROPERTY GRAPH once (records the exact result in results/)
  verify   run node/edge count checks and each traversal as plain SQL and as GQL

Uses gcp/semantic/semantic.py for config loading, templating and bq execution.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "semantic"))
import semantic  # noqa: E402

DDL_FILE = HERE / "hotel_graph.sql"
QUERIES_DIR = HERE / "queries"
BUILD_DIR = HERE / "build"
RESULTS_DIR = HERE / "results"
SAMPLE_ROWS = 5  # traversal rows kept in results/verify.json (full sets are compared first)

# label -> (dataset key in template, table, key column, probe property for consumed-endpoint checks)
NODES: dict[str, tuple[str, str, str, str]] = {
    "Property": ("ops", "properties", "property_id", "property_name"),
    "Room": ("ops", "rooms", "room_id", "room_number"),
    "Guest": ("svc", "guests", "guest_id", "last_name"),
    "Reservation": ("svc", "reservations", "reservation_id", "check_in"),
    "Stay": ("svc", "stays", "stay_id", "room_id"),
    "Outlet": ("ops", "outlets", "outlet_id", "outlet_name"),
    "Folio": ("svc", "folios", "folio_id", "balance"),
    "SpecialRequest": ("svc", "special_requests", "special_request_id", "request_type"),
    "MaintenanceRequest": ("ops", "maintenance_requests", "maintenance_request_id", "request_type"),
    "WorkOrder": ("ops", "work_orders", "work_order_id", "priority"),
}

# label -> (backing dataset key, table, source label, source fk column, destination label,
#           destination column on the edge table)
EDGES: dict[str, tuple[str, str, str, str, str, str]] = {
    "PropertyHasRoom": ("ops", "rooms", "Property", "property_id", "Room", "room_id"),
    "GuestBookedReservation": ("svc", "reservations", "Guest", "guest_id", "Reservation",
                               "reservation_id"),
    "ReservationResultedInStay": ("svc", "stays", "Reservation", "reservation_id", "Stay",
                                  "stay_id"),
    "StayAssignedRoom": ("svc", "stays", "Stay", "stay_id", "Room", "room_id"),
    "StayHasFolio": ("svc", "folios", "Stay", "stay_id", "Folio", "folio_id"),
    "ReservationHasSpecialRequest": ("svc", "special_requests", "Reservation", "reservation_id",
                                     "SpecialRequest", "special_request_id"),
    "StayTriggeredMaintenanceRequest": ("ops", "maintenance_requests", "Stay", "stay_id",
                                        "MaintenanceRequest", "maintenance_request_id"),
    "MaintenanceRequestTracksWorkOrder": ("ops", "work_orders", "MaintenanceRequest",
                                          "maintenance_request_id", "WorkOrder", "work_order_id"),
}

# Node properties whose name differs from the source column (renamed in the DDL).
PROBE_COLUMN = {"property_name": "name", "outlet_name": "name"}


def _table(values: dict[str, str], ds_key: str, table: str) -> str:
    return f"`{values['project']}.{values[ds_key]}.{table}`"


def graph_ref(values: dict[str, str]) -> str:
    return f"`{values['project']}.{values['sem']}.{values['graph']}`"


def ddl(values: dict[str, str]) -> str:
    return semantic.render(DDL_FILE.read_text(), values)


def node_count_sql(values: dict[str, str]) -> str:
    parts = [
        f"SELECT '{label}' AS element, 'node' AS kind, COUNT(*) AS table_rows, "
        f"COUNT(DISTINCT {key}) AS distinct_keys, COUNTIF({key} IS NULL) AS null_keys "
        f"FROM {_table(values, ds, table)}"
        for label, (ds, table, key, _probe) in NODES.items()
    ]
    return "\nUNION ALL\n".join(parts) + "\nORDER BY kind DESC, element"


def edge_count_sql(values: dict[str, str]) -> str:
    """Plain-SQL edge counts: raw rows and rows whose both endpoints resolve to nodes."""
    parts = []
    for label, (ds, table, src, src_fk, dst, dst_col) in EDGES.items():
        s_ds, s_table, s_key, _ = NODES[src]
        d_ds, d_table, d_key, _ = NODES[dst]
        parts.append(
            f"SELECT '{label}' AS element, 'edge' AS kind, COUNT(*) AS table_rows, "
            f"COUNTIF(s.{s_key} IS NOT NULL AND d.{d_key} IS NOT NULL) AS resolved_edges, "
            f"COUNTIF(e.{src_fk} IS NULL) AS null_source_keys, "
            f"COUNTIF(e.{src_fk} IS NOT NULL AND s.{s_key} IS NULL) AS orphan_source_keys\n"
            f"FROM {_table(values, ds, table)} AS e\n"
            f"LEFT JOIN {_table(values, s_ds, s_table)} AS s ON s.{s_key} = e.{src_fk}\n"
            f"LEFT JOIN {_table(values, d_ds, d_table)} AS d ON d.{d_key} = e.{dst_col}"
        )
    return "\nUNION ALL\n".join(parts) + "\nORDER BY element"


def gql_edge_count_sql(values: dict[str, str]) -> str:
    """Consumed-endpoint GQL count per edge label (must equal resolved_edges above)."""
    parts = []
    for label, (_ds, _table, src, _fk, dst, _col) in EDGES.items():
        s_probe = NODES[src][3]
        d_probe = NODES[dst][3]
        parts.append(
            f"SELECT '{label}' AS element, COUNT(*) AS gql_edges, "
            f"COUNTIF(src_probe IS NULL) AS src_probe_nulls, "
            f"COUNTIF(dst_probe IS NULL) AS dst_probe_nulls\n"
            f"FROM GRAPH_TABLE({graph_ref(values)}\n"
            f"  MATCH (s:{src})-[:{label}]->(d:{dst})\n"
            f"  RETURN s.{s_probe} AS src_probe, d.{d_probe} AS dst_probe)"
        )
    return "\nUNION ALL\n".join(parts) + "\nORDER BY element"


def gql_node_count_sql(values: dict[str, str]) -> str:
    parts = [
        f"SELECT '{label}' AS element, COUNT(*) AS gql_nodes, COUNTIF(probe IS NULL) AS probe_nulls "
        f"FROM GRAPH_TABLE({graph_ref(values)} MATCH (n:{label}) "
        f"RETURN n.{probe} AS probe)"
        for label, (_ds, _t, _k, probe) in NODES.items()
    ]
    return "\nUNION ALL\n".join(parts) + "\nORDER BY element"


def query_pairs(values: dict[str, str]) -> list[tuple[str, str, str]]:
    """(name, gql, plain_sql) for every traversal in queries/."""
    pairs = []
    for gql_path in sorted(QUERIES_DIR.glob("*.gql.sql")):
        name = gql_path.name[: -len(".gql.sql")]
        check_path = QUERIES_DIR / f"{name}.check.sql"
        if not check_path.exists():
            raise FileNotFoundError(f"missing plain-SQL check for {gql_path.name}")
        pairs.append((name, semantic.render(gql_path.read_text(), values),
                      semantic.render(check_path.read_text(), values)))
    return pairs


def cmd_render(values: dict[str, str], out_dir: Path = BUILD_DIR) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {"hotel_graph.sql": ddl(values),
             "counts_nodes.sql": node_count_sql(values),
             "counts_edges.sql": edge_count_sql(values),
             "counts_nodes.gql.sql": gql_node_count_sql(values),
             "counts_edges.gql.sql": gql_edge_count_sql(values)}
    for name, gql, check in query_pairs(values):
        files[f"{name}.gql.sql"] = gql
        files[f"{name}.check.sql"] = check
    paths = []
    for name, text in files.items():
        path = out_dir / name
        path.write_text(text + "\n")
        paths.append(path)
    return paths


def _record(name: str, payload: dict[str, Any]) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / name).write_text(json.dumps(payload, indent=2, default=str) + "\n")


def _scrub(text: str, cfg: dict[str, Any]) -> str:
    return text.replace(cfg["project_id"], "<project>")


def cmd_create(cfg: dict[str, Any], dry_run: bool) -> int:
    values = semantic.template_values(cfg)
    try:
        semantic.bq_query(cfg, ddl(values), dry_run=dry_run)
        outcome = {"statement": "CREATE PROPERTY GRAPH", "dry_run": dry_run, "status": "ok"}
        code = 0
    except RuntimeError as exc:
        outcome = {"statement": "CREATE PROPERTY GRAPH", "dry_run": dry_run, "status": "error",
                   "error": _scrub(str(exc).strip(), cfg)}
        code = 1
    _record("create_dry_run.json" if dry_run else "create.json", outcome)
    print(json.dumps(outcome, indent=2))
    return code


def _try(cfg: dict[str, Any], sql: str) -> dict[str, Any]:
    try:
        return {"status": "ok", "rows": semantic.bq_query(cfg, sql)}
    except RuntimeError as exc:
        return {"status": "error", "error": _scrub(str(exc).strip(), cfg)}


def cmd_verify(cfg: dict[str, Any]) -> int:
    values = semantic.template_values(cfg)
    report: dict[str, Any] = {
        "plain_node_counts": _try(cfg, node_count_sql(values)),
        "plain_edge_counts": _try(cfg, edge_count_sql(values)),
        "gql_node_counts": _try(cfg, gql_node_count_sql(values)),
        "gql_edge_counts": _try(cfg, gql_edge_count_sql(values)),
        "traversals": {},
    }
    for name, gql, check in query_pairs(values):
        plain = _try(cfg, check)
        graph = _try(cfg, gql)
        entry = {"plain_sql": plain, "gql": graph}
        if plain["status"] == "ok" and graph["status"] == "ok":
            entry["match"] = _normalise(plain["rows"]) == _normalise(graph["rows"])
        for result in (plain, graph):
            if result["status"] == "ok":
                result["row_count"] = len(result["rows"])
                result["rows"] = result["rows"][:SAMPLE_ROWS]
        report["traversals"][name] = entry
    _record("verify.json", report)
    print(json.dumps(report, indent=2, default=str)[:20000])
    failed = [k for k, v in report.items() if k != "traversals" and v["status"] != "ok"]
    failed += [n for n, t in report["traversals"].items() if not t.get("match")]
    return 1 if failed else 0


def _normalise(rows: list[dict[str, Any]]) -> list[tuple]:
    """Compare result sets by values only (GQL and SQL may name columns differently)."""
    return sorted(tuple(str(v) for v in row.values()) for row in rows)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=semantic.DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("render")
    create_p = sub.add_parser("create")
    create_p.add_argument("--dry-run", action="store_true")
    sub.add_parser("verify")
    args = parser.parse_args(argv)
    cfg = semantic.load_config(args.config)
    if args.command == "render":
        for p in cmd_render(semantic.template_values(cfg)):
            print(p.relative_to(HERE.parent.parent))
        return 0
    if args.command == "create":
        return cmd_create(cfg, args.dry_run)
    return cmd_verify(cfg)


if __name__ == "__main__":
    sys.exit(main())
