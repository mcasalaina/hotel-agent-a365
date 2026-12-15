"""Deploy individual Hotel Databricks components after the workspace is reachable."""

import argparse
import json
import re
from pathlib import Path

from build_dashboard import build as dashboard
from build_genie import build as genie, identifier
from workspace import FOLDER, ROOT, Workspace


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("subscription")
    parser.add_argument("component", choices=(
        "warehouse", "schemas", "stage", "initial_load", "aggregate_refresh",
        "ontology", "metrics", "genie", "dashboard",
    ))
    parser.add_argument("--catalog", default="hotel")
    parser.add_argument("--warehouse")
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", args.catalog):
        parser.error("Use a lowercase Unity Catalog identifier.")
    if args.component in {"schemas", "ontology", "metrics", "genie", "dashboard"} and not args.warehouse:
        parser.error(f"{args.component} requires --warehouse.")
    if args.component == "stage" and not args.source:
        parser.error("stage requires --source.")

    w = Workspace(args.host, args.subscription)
    if args.component == "warehouse":
        print(w.create_warehouse())
    elif args.component == "schemas":
        for statement in (
            "CREATE SCHEMA IF NOT EXISTS hotel_operations",
            "CREATE SCHEMA IF NOT EXISTS hotel_guest_services",
            "CREATE VOLUME IF NOT EXISTS hotel_operations.staging",
        ):
            w.sql(args.warehouse, args.catalog, statement)
    elif args.component == "stage":
        w.stage(args.catalog, args.source)
    elif args.component in {"initial_load", "aggregate_refresh"}:
        print(w.notebook_job(args.component, args.catalog))
    elif args.component in {"ontology", "metrics"}:
        filename = {"ontology": "ontology.sql", "metrics": "metric_views.sql"}[args.component]
        text = (ROOT / "databricks" / filename).read_text(encoding="utf-8")
        for statement in re.sub(r"^--[^\n]*\n", "", text, flags=re.MULTILINE).split(";"):
            statement = statement.strip()
            if statement and statement != "USE CATALOG hotel":
                w.sql(args.warehouse, args.catalog, statement)
    else:
        w.request("POST", "/api/2.0/workspace/mkdirs", {"path": FOLDER})
        if args.component == "genie":
            result = w.request("POST", "/api/2.0/genie/agents?genie_agent_id=" + identifier("agent", "hotel"), {
                **genie(args.catalog, args.warehouse), "parent_path": FOLDER,
            })
            print(result["name"])
        else:
            result = w.request("POST", "/api/2.0/lakeview/dashboards", {
                "display_name": "Hotel Operations Dashboard",
                "warehouse_id": args.warehouse,
                "parent_path": FOLDER,
                "serialized_dashboard": json.dumps(dashboard(args.catalog)),
            })
            print(result["dashboard_id"])


if __name__ == "__main__":
    main()
