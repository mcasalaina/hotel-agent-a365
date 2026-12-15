"""Exercise the ported action jobs against isolated test schemas (never the authoritative ones)."""

import argparse
import json
import uuid

from run_job import run
from workspace import Workspace

TEST_SCHEMAS = {
    "hotel_operations_lakehouse_id": "hotel_test_operations",
    "hotel_guest_services_lakehouse_id": "hotel_test_guest_services",
}

CASES = [
    ("HotelReservationAction", "create", None, {
        "reservation_id": "RES-DBX-TEST-001", "guest_id": "GST-000001", "property_id": "HTL-004",
        "room_type_id": "HTL-004-RT-03", "check_in": "2026-12-20", "check_out": "2026-12-22", "room_count": 1,
        "rate_total": 500.0, "currency": "USD", "channel": "direct", "cancellation_policy": "flexible",
    }),
    ("HotelReservationAction", "change", 1, {
        "reservation_id": "RES-DBX-TEST-001", "guest_id": "GST-000001", "property_id": "HTL-004",
        "room_type_id": "HTL-004-RT-03", "check_in": "2026-12-20", "check_out": "2026-12-23", "room_count": 1,
        "rate_total": 750.0, "currency": "USD", "channel": "direct", "cancellation_policy": "flexible",
    }),
    ("HotelRestaurantAction", "create", None, {
        "restaurant_reservation_id": "RR-DBX-TEST-001", "guest_id": "GST-000001", "property_id": "HTL-004",
        "outlet_id": "HTL-004-OUT-01", "reservation_at": "2026-12-20T19:00:00Z", "party_size": 2, "status": "confirmed",
    }),
    ("HotelBillingDisputeAction", "open", None, {
        "billing_dispute_id": "BD-DBX-TEST-001", "folio_id": "FOL-0000001", "dispute_type": "parking", "amount": 12.5,
    }),
    ("HotelServiceRequestAction", "create", None, {
        "scope": "special_request", "entity_id": "SR-DBX-TEST-001", "property_id": "HTL-004", "status": "open",
        "reservation_id": "RES-FAMILY-2026", "guest_id": "GST-000001", "request_type": "crib",
        "requested_at": "2026-11-08T18:00:00Z", "details": "Crib for the family room.",
        "create_operations_follow_up": True,
    }),
    ("HotelServiceRequestAction", "create", None, {
        "scope": "maintenance_request", "entity_id": "MR-DBX-TEST-001", "property_id": "HTL-004", "status": "open",
        "stay_id": "STY-0000002", "room_id": "HTL-004-RM-002", "request_type": "plumbing",
        "reported_at": "2026-11-08T18:30:00Z", "priority": "high",
    }),
]


def clean(workspace: Workspace, warehouse: str, catalog: str) -> None:
    """Remove rows left by earlier test runs so create cases don't conflict."""
    for schema in TEST_SCHEMAS.values():
        columns = workspace.sql(warehouse, catalog,
                                "SELECT c.table_name, c.column_name FROM information_schema.columns c "
                                "JOIN information_schema.tables t USING (table_schema, table_name) "
                                f"WHERE c.table_schema = '{schema}' AND t.table_type <> 'VIEW' "
                                "AND c.data_type = 'STRING' "
                                "AND (c.column_name LIKE '%\\_id' OR c.column_name = 'idempotency_key')")
        by_table: dict[str, list[str]] = {}
        for table, column in columns.get("result", {}).get("data_array", []):
            by_table.setdefault(table, []).append(column)
        for table, names in by_table.items():
            condition = " OR ".join(f"{name} LIKE '%DBX-TEST%'" for name in names)
            workspace.sql(warehouse, catalog, f"DELETE FROM {schema}.{table} WHERE {condition}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("subscription")
    parser.add_argument("catalog")
    parser.add_argument("warehouse")
    args = parser.parse_args()
    workspace = Workspace(args.host, args.subscription)
    clean(workspace, args.warehouse, args.catalog)
    jobs = {job["settings"]["name"]: job["job_id"] for job in workspace.request("GET", "/api/2.2/jobs/list?limit=100")["jobs"]}
    failed = False
    for title, action, version, payload in CASES:
        params = {
            **TEST_SCHEMAS,
            "workspace_id": args.catalog,
            "action": action,
            "confirmation_id": str(uuid.uuid4()),
            "idempotency_key": str(uuid.uuid4()),
            "expected_record_version": str(version or 1),
            "request_payload_json": json.dumps(payload),
        }
        runs = [run(workspace, jobs[title], params)]
        if action in {"create", "open"}:
            runs.append(run(workspace, jobs[title], params))
        for attempt, outcome in enumerate(runs):
            output = json.loads(outcome["output"] or "{}")
            ok = outcome["result"] == "SUCCESS" and (attempt == 0 or output.get("status") == "idempotent_replay")
            failed |= not ok
            print(json.dumps({"job": title, "action": action, "replay": bool(attempt), "ok": ok,
                              "result": outcome["result"], "error": outcome["error"], "output": output}), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
