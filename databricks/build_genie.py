"""Render the Hotel Genie Agent definition for the structured Genie Agents API."""

import argparse
import json
import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
GATES = ROOT / "fabric/data-agent/draft/quality-gates.json"
DRAFT = ROOT / "fabric/data-agent/draft/instructions.md"


def identifier(group: str, key: str) -> str:
    return uuid5(NAMESPACE_URL, f"hotel-genie/{group}/{key}").hex


def build(catalog: str, warehouse_id: str) -> dict:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", catalog):
        raise ValueError("Invalid Unity Catalog identifier.")
    gates = json.loads(GATES.read_text(encoding="utf-8"))
    ops = f"{catalog}.hotel_operations"
    svc = f"{catalog}.hotel_guest_services"
    columns = "r.reservation_id, p.name AS property_name, r.property_id, r.check_in, r.check_out, r.status"
    booking = f"{svc}.reservations r JOIN {ops}.properties p ON p.property_id = r.property_id"
    queries = {
        "known-folio-minibar-dispute": (
            f"SELECT folio_id, dispute_type, amount, status FROM {svc}.billing_disputes "
            "WHERE folio_id = 'FOL-0000001' AND dispute_type = 'minibar'"
        ),
        "official-property-name-routing": f"SELECT name FROM {ops}.properties WHERE property_id = 'HTL-004'",
        "scottsdale-parking-transport-hours": (
            f"SELECT name, parking, transport, pool_hours FROM {ops}.properties WHERE property_id = 'HTL-004'"
        ),
        "past-reservation-strict-boundary": (
            f"SELECT {columns} FROM {booking} WHERE r.reservation_id = 'RES-FOLIO-2026' "
            "AND r.status = 'completed' AND r.check_out < DATE '2026-11-08'"
        ),
        "future-maria-reservation-strict-boundary": (
            f"SELECT {columns} FROM {booking} JOIN {svc}.guests g ON g.guest_id = r.guest_id "
            "WHERE LOWER(g.first_name) = 'maria' AND LOWER(g.last_name) = 'garcia' "
            "AND r.check_in > DATE '2026-11-08' AND r.status IN ('future', 'arriving') "
            "ORDER BY r.check_in, r.reservation_id LIMIT 1"
        ),
        "semantic-model-completed-stays": (
            f"SELECT MEASURE(`Completed Stay Count`) AS completed_stay_count FROM {svc}.hotel_property_kpis"
        ),
        "family-reservation-room-count": (
            f"SELECT {columns}, r.room_count FROM {booking} "
            "WHERE r.guest_id = 'GST-000001' AND r.reservation_id = 'RES-FAMILY-2026'"
        ),
    }
    examples = []
    benchmarks = []
    for check in gates["isolationChecks"]:
        key = check["name"]
        question = check["question"]
        sql = queries[key]
        examples.append({"id": identifier("example", key), "question": question, "sql": sql})
        benchmarks.append({
            "id": identifier("benchmark", key),
            "question": question,
            "answer": [{"format": "GENIE_AGENT_BENCHMARK_ANSWER_FORMAT_SQL", "content": sql}],
            "evaluation_note": "Expected terms: " + ", ".join(check["expectedTerms"]),
        })

    tables = {
        f"{ops}.properties": "Authoritative property name, facilities, parking, transport, and pool hours. Join by property_id.",
        f"{ops}.rooms": "Authoritative physical room inventory. Join to stays by room_id.",
        f"{ops}.room_types": "Room type details. Join to rooms and reservations by room_type_id.",
        f"{ops}.daily_inventory": "Room-type inventory by property and service date.",
        f"{ops}.daily_rates": "Room-type prices and rate plans by property and service date.",
        f"{ops}.outlets": "Authoritative outlet details. Join to restaurant reservations by outlet_id.",
        f"{ops}.maintenance_requests": "Authoritative maintenance cases. The stay_id link is the stay that triggered the request.",
        f"{ops}.work_orders": "Maintenance work orders. Join through maintenance_request_id, not property alone.",
        f"{svc}.guests": "Guest identity. Join by guest_id. Prefer an exact guest ID when supplied.",
        f"{svc}.reservations": "One row per reservation. Use the recorded room_count, not a count of stay or guest rows.",
        f"{svc}.stays": "Recorded stay rows, including planned rows where present. Do not invent a stay for a reservation.",
        f"{svc}.folios": "Authoritative guest account statements. Join to stays by stay_id.",
        f"{svc}.folio_transactions": "Itemized ledger rows. Join to folios by folio_id.",
        f"{svc}.payments": "Folio payments. Join to folios by folio_id.",
        f"{svc}.billing_disputes": "Disputed folio charges. Filter by exact folio ID and charge type if supplied.",
        f"{svc}.special_requests": "Guest service requests. Join to reservations by reservation_id.",
        f"{svc}.restaurant_reservations": "Dining reservations. Join to outlets by outlet_id.",
        f"{svc}.hotel_property_kpis": "Governed OCC, ADR, RevPAR, ALOS, Room Revenue, and Completed Stay Count.",
        f"{svc}.hotel_booking_kpis": "Governed booking, cancellation, no-show and booked revenue measures.",
        f"{svc}.hotel_maintenance_kpis": "Governed maintenance response metrics.",
        f"{svc}.hotel_request_kpis": "Governed guest service request counts.",
        f"{svc}.hotel_restaurant_kpis": "Governed covers and restaurant reservation counts.",
        f"{svc}.hotel_dispute_kpis": "Governed billing dispute counts and amounts.",
    }
    instructions = (
        f"Use {ops} for operational master and events, {svc} for guest-service records, and the "
        "hotel_* metric views for governed measures (HotelOperationsModel in the Fabric questions). "
        "Resolve property names through properties; include internal IDs only when explicitly requested. "
        "For chain totals and breakdowns, preserve properties with zero matching facts. "
        "The fixed business reference date is 2026-11-08: past completed/departed/no-show/cancelled "
        "reservations require check_out < DATE '2026-11-08'; future/arriving require "
        "check_in > DATE '2026-11-08'; in-house spans the boundary strictly. Exclude boundary dates "
        "from past and future. Use ISO dates. No reservation creation time is available. Report "
        "stored room_count. Use exact identifiers and explicit joins for traversal, and state where "
        "links end. Do not claim a graph was queried. Read only. Cite actual tables or metrics.\n\n"
        + DRAFT.read_text(encoding="utf-8").split("## Acronym compendium", 1)[1].strip()
        + "\nCanonical aliases: "
        + ", ".join(f"{key} = {value}" for key, value in gates["requiredAcronyms"].items())
    )
    return {
        "display_name": "Hotel Operations Genie",
        "description": "Read-only hotel operations, guest services, and governed performance metrics.",
        "warehouse_id": warehouse_id,
        "definition": {
            "resources": {
                "tables": [{"identifier": name, "description": tables[name]} for name in sorted(tables)],
            },
            "instructions": {
                "text_instruction": {"id": identifier("instruction", "hotel"), "content": instructions},
                "example_question_sqls": sorted(examples, key=lambda item: item["id"]),
            },
            "benchmarks": {"questions": sorted(benchmarks, key=lambda item: item["id"], reverse=True)},
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog")
    parser.add_argument("warehouse_id")
    args = parser.parse_args()
    print(json.dumps(build(args.catalog, args.warehouse_id), indent=2))
