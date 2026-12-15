"""Deploy individual Hotel Databricks components after the workspace is reachable."""

import argparse
import json
import re
from pathlib import Path

from build_dashboard import build as dashboard
from build_genie import build as genie, identifier
from build_notebook import PORTS
from workspace import FOLDER, ROOT, Workspace


DOMAINS = (
    ("hotel", "Hotel", None, "Hotel estate migrated from Fabric",
     "Authoritative hotel data: 20 properties, rooms, guests, reservations, stays, folios, special "
     "requests, maintenance and work orders. Mirrors the Fabric HotelOperationsOntology entities and "
     "relationships."),
    ("hotel-operations", "Hotel/Operations", "hotel",
     "Properties, rooms, outlets, maintenance and work orders",
     "Operational master data and events. Mirrors Fabric lakehouse HotelOperations."),
    ("hotel-guest-services", "Hotel/GuestServices", "hotel",
     "Guests, reservations, stays, folios, payments, disputes and requests",
     "Guest servicing facts and action control records. Mirrors Fabric lakehouse HotelGuestServices."),
)
SHORTCUTS = ("properties", "room_types", "daily_inventory", "outlets", "maintenance_requests",
             "property_daily_metrics", "work_orders")


def exists(error: Exception) -> bool:
    return "ALREADY_EXISTS" in str(error) or "already exists" in str(error)


def governance(w: Workspace, args: argparse.Namespace) -> None:
    """Create Hotel domains, tag schemas and tables, and certify the authoritative tables."""
    for domain_id, tag_key, parent, subtitle, description in DOMAINS:
        try:
            w.request("POST", "/api/2.1/tag-policies", {"tag_key": tag_key, "description": subtitle})
        except Exception as error:
            if not exists(error):
                raise
        body = {"tag_key": tag_key, "subtitle": subtitle, "description": description, "draft": False}
        if parent:
            body["parent_domain_id"] = parent
        try:
            w.request("POST", f"/api/2.0/domains?domain_id={domain_id}", body)
        except Exception as error:
            if not exists(error):
                raise
    for schema, tag_key in ((args.operations_schema, "Hotel/Operations"),
                            (args.guest_services_schema, "Hotel/GuestServices")):
        w.sql(args.warehouse, args.catalog, f"SET TAG ON SCHEMA {schema} `{tag_key}`")
        rows = w.sql(args.warehouse, args.catalog,
                     "SELECT table_name, table_type FROM information_schema.tables "
                     f"WHERE table_schema = '{schema}' ORDER BY table_name")
        for name, table_type in rows.get("result", {}).get("data_array", []):
            w.sql(args.warehouse, args.catalog, f"SET TAG ON TABLE {schema}.{name} `{tag_key}`")
            # Shortcut views are aliases of the operations tables, which carry the certification.
            if not (table_type == "VIEW" and name.startswith("ops_")):
                w.sql(args.warehouse, args.catalog,
                      f"SET TAG ON TABLE {schema}.{name} `system.certification_status` = `certified`")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("subscription")
    parser.add_argument("component", choices=(
        "warehouse", "schemas", "stage", "initial_load", "aggregate_refresh",
        "ontology", "metrics", "genie", "dashboard", "shortcuts",
        "deterministic_reset", "validation", "reservation_action", "restaurant_action",
        "billing_dispute_action", "service_request_action", "governance",
    ))
    parser.add_argument("--operations-schema", default="hotel_operations")
    parser.add_argument("--guest-services-schema", default="hotel_guest_services")
    parser.add_argument("--catalog", default="hotel")
    parser.add_argument("--warehouse")
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", args.catalog):
        parser.error("Use a lowercase Unity Catalog identifier.")
    if args.component in {"schemas", "ontology", "metrics", "genie", "dashboard", "shortcuts", "governance"} and not args.warehouse:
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
    elif args.component == "shortcuts":
        for schema in (args.operations_schema, args.guest_services_schema):
            if not re.fullmatch(r"[a-z][a-z0-9_]*", schema):
                parser.error("Use lowercase schema identifiers.")
        # Fabric HotelGuestServices exposes these HotelOperations tables as OneLake shortcuts.
        for table in SHORTCUTS:
            w.sql(args.warehouse, args.catalog,
                  f"CREATE OR REPLACE VIEW {args.guest_services_schema}.ops_{table} "
                  f"COMMENT 'Analog of the Fabric ops_{table} shortcut.' "
                  f"AS SELECT * FROM {args.operations_schema}.{table}")
    elif args.component == "governance":
        governance(w, args)
    elif args.component in {"initial_load", "aggregate_refresh"} or args.component in PORTS:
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
