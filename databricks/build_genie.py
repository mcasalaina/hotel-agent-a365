"""Render the Hotel Genie Agent definition for the structured Genie Agents API."""

import argparse
import json
import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
GATES = ROOT / "fabric/data-agent/draft/quality-gates.json"
DRAFT = ROOT / "fabric/data-agent/draft/instructions.md"

FEWSHOTS = ROOT / "fabric/data-agent/draft/Files/Config/draft"
OPS_TABLES = {"properties", "rooms", "room_types", "daily_inventory", "daily_rates", "outlets",
              "maintenance_requests", "work_orders", "property_daily_metrics", "rate_plans"}

# The eight HotelOperationsOntology relationships as Genie join specs.
RELATIONSHIPS = [
    ("PropertyHasRoom", "hotel_operations.rooms", "hotel_operations.properties",
     "rooms.property_id = properties.property_id", "MANY_TO_ONE"),
    ("GuestBookedReservation", "hotel_guest_services.reservations", "hotel_guest_services.guests",
     "reservations.guest_id = guests.guest_id", "MANY_TO_ONE"),
    ("ReservationResultedInStay", "hotel_guest_services.stays", "hotel_guest_services.reservations",
     "stays.reservation_id = reservations.reservation_id", "MANY_TO_ONE"),
    ("StayAssignedRoom", "hotel_guest_services.stays", "hotel_operations.rooms",
     "stays.room_id = rooms.room_id", "MANY_TO_ONE"),
    ("StayHasFolio", "hotel_guest_services.folios", "hotel_guest_services.stays",
     "folios.stay_id = stays.stay_id", "MANY_TO_ONE"),
    ("ReservationHasSpecialRequest", "hotel_guest_services.special_requests", "hotel_guest_services.reservations",
     "special_requests.reservation_id = reservations.reservation_id", "MANY_TO_ONE"),
    ("StayTriggeredMaintenanceRequest", "hotel_operations.maintenance_requests", "hotel_guest_services.stays",
     "maintenance_requests.stay_id = stays.stay_id", "MANY_TO_ONE"),
    ("MaintenanceRequestTracksWorkOrder", "hotel_operations.work_orders", "hotel_operations.maintenance_requests",
     "work_orders.maintenance_request_id = maintenance_requests.maintenance_request_id", "MANY_TO_ONE"),
]

# Reference SQL for the Fabric isolation checks. Used only as benchmarks, never as examples.
BENCHMARK_SQL = {
    "known-folio-minibar-dispute": "SELECT folio_id, dispute_type, amount, status FROM {svc}.billing_disputes WHERE folio_id = 'FOL-0000001' AND dispute_type = 'minibar'",
    "official-property-name-routing": "SELECT name FROM {ops}.properties WHERE property_id = 'HTL-004'",
    "scottsdale-parking-transport-hours": "SELECT name, parking, transport, pool_hours FROM {ops}.properties WHERE property_id = 'HTL-004'",
    "past-reservation-strict-boundary": "SELECT r.reservation_id, p.name AS property_name, r.check_in, r.check_out, r.status FROM {svc}.reservations r JOIN {ops}.properties p USING (property_id) WHERE r.reservation_id = 'RES-FOLIO-2026' AND r.status = 'completed' AND r.check_out < DATE '2026-11-08'",
    "future-maria-reservation-strict-boundary": "SELECT r.reservation_id, p.name AS property_name, r.property_id, r.check_in, r.check_out, r.status FROM {svc}.reservations r JOIN {ops}.properties p USING (property_id) JOIN {svc}.guests g USING (guest_id) WHERE g.first_name = 'Maria' AND g.last_name = 'Garcia' AND r.check_in > DATE '2026-11-08' AND r.status IN ('future', 'arriving') ORDER BY r.check_in LIMIT 1",
    "semantic-model-completed-stays": "SELECT MEASURE(`Completed Stay Count`) FROM {svc}.hotel_property_kpis",
    "family-reservation-room-count": "SELECT reservation_id, room_count FROM {svc}.reservations WHERE guest_id = 'GST-000001' AND reservation_id = 'RES-FAMILY-2026'",
}

# Fabric DAX and GQL few-shots translated to Databricks SQL over metric views and key joins.
TRANSLATED = {
    "What are OCC and ADR by property?": "SELECT property_name, MEASURE(OCC) AS occ, MEASURE(ADR) AS adr FROM {svc}.hotel_property_kpis GROUP BY ALL ORDER BY property_name",
    "How are cancellation rate and no-show rate trending by day?": "SELECT service_date, MEASURE(`Cancellation Rate`) AS cancellation_rate, MEASURE(`No Show Rate`) AS no_show_rate FROM {svc}.hotel_booking_kpis GROUP BY ALL ORDER BY service_date",
    "What is RevPAR by property?": "SELECT property_name, MEASURE(RevPAR) AS revpar FROM {svc}.hotel_property_kpis GROUP BY ALL ORDER BY property_name",
    "What is average length of stay by property?": "SELECT property_name, MEASURE(ALOS) AS alos FROM {svc}.hotel_property_kpis GROUP BY ALL ORDER BY property_name",
    "Show room revenue by service date.": "SELECT service_date, MEASURE(`Room Revenue`) AS room_revenue FROM {svc}.hotel_property_kpis GROUP BY ALL ORDER BY service_date",
    "Compare occupancy and RevPAR over time.": "SELECT service_date, MEASURE(OCC) AS occ, MEASURE(RevPAR) AS revpar FROM {svc}.hotel_property_kpis GROUP BY ALL ORDER BY service_date",
    "Compare cancellation rate by booking channel.": "SELECT channel, MEASURE(`Cancellation Rate`) AS cancellation_rate FROM {svc}.hotel_booking_kpis GROUP BY ALL ORDER BY channel",
    "Compare no-show rate by booking channel.": "SELECT channel, MEASURE(`No Show Rate`) AS no_show_rate FROM {svc}.hotel_booking_kpis GROUP BY ALL ORDER BY channel",
    "Show governed maintenance response hours by property.": "SELECT property_name, MEASURE(`Maintenance Response Hours`) AS maintenance_response_hours FROM {svc}.hotel_maintenance_kpis GROUP BY ALL ORDER BY property_name",
    "Show occupancy, rate, and revenue KPIs together.": "SELECT MEASURE(OCC) AS occ, MEASURE(ADR) AS adr, MEASURE(RevPAR) AS revpar, MEASURE(`Room Revenue`) AS room_revenue FROM {svc}.hotel_property_kpis",
    "What is the chainwide Completed Stay Count?": "SELECT MEASURE(`Completed Stay Count`) AS completed_stay_count FROM {svc}.hotel_property_kpis",
    "Trace a guest stay from reservation to room and property.": "SELECT g.guest_id, r.reservation_id, s.stay_id, rm.room_id, p.property_id, p.name FROM {svc}.guests g JOIN {svc}.reservations r ON r.guest_id = g.guest_id JOIN {svc}.stays s ON s.reservation_id = r.reservation_id JOIN {ops}.rooms rm ON rm.room_id = s.room_id JOIN {ops}.properties p ON p.property_id = rm.property_id WHERE g.guest_id = 'GST-000001'",
    "Show maintenance work connected to a stay.": "SELECT s.stay_id, m.maintenance_request_id, m.request_type, m.status, w.work_order_id, w.status AS work_order_status FROM {svc}.stays s JOIN {ops}.maintenance_requests m ON m.stay_id = s.stay_id JOIN {ops}.work_orders w ON w.maintenance_request_id = m.maintenance_request_id WHERE s.stay_id = 'STY-0000001'",
    "Which reservations were booked by a guest?": "SELECT g.guest_id, r.reservation_id, r.check_in, r.check_out, r.status FROM {svc}.guests g JOIN {svc}.reservations r ON r.guest_id = g.guest_id WHERE g.guest_id = 'GST-000005'",
    "Which stay resulted from a reservation?": "SELECT r.reservation_id, s.stay_id, s.status FROM {svc}.reservations r JOIN {svc}.stays s ON s.reservation_id = r.reservation_id WHERE r.reservation_id = 'RES-0000001'",
    "Trace a reservation to a maintenance request.": "SELECT r.reservation_id, s.stay_id, m.maintenance_request_id, m.request_type, m.status FROM {svc}.reservations r JOIN {svc}.stays s ON s.reservation_id = r.reservation_id JOIN {ops}.maintenance_requests m ON m.stay_id = s.stay_id WHERE r.reservation_id = 'RES-0000002'",
    "Show guests connected to completed stays.": "SELECT g.guest_id, r.reservation_id, s.stay_id, s.status FROM {svc}.guests g JOIN {svc}.reservations r ON r.guest_id = g.guest_id JOIN {svc}.stays s ON s.reservation_id = r.reservation_id",
    "Show maintenance requests triggered by stays.": "SELECT s.stay_id, m.maintenance_request_id, m.request_type, m.status FROM {svc}.stays s JOIN {ops}.maintenance_requests m ON m.stay_id = s.stay_id",
    "Trace a guest reservation into its realized stay.": "SELECT g.guest_id, r.reservation_id, s.stay_id, s.status FROM {svc}.guests g JOIN {svc}.reservations r ON r.guest_id = g.guest_id JOIN {svc}.stays s ON s.reservation_id = r.reservation_id WHERE g.guest_id = 'GST-000001'",
    "Which maintenance requests relate to STY-0000001?": "SELECT s.stay_id, m.maintenance_request_id, m.request_type, m.status FROM {svc}.stays s JOIN {ops}.maintenance_requests m ON m.stay_id = s.stay_id WHERE s.stay_id = 'STY-0000001'",
    "Show the guest and reservation path for RES-0000001.": "SELECT g.guest_id, g.first_name, g.last_name, r.reservation_id, r.status FROM {svc}.guests g JOIN {svc}.reservations r ON r.guest_id = g.guest_id WHERE r.reservation_id = 'RES-0000001'",
}


def fabric_examples(ops: str, svc: str) -> list[tuple[str, str]]:
    """Port every Fabric Data Agent few-shot. Lakehouse SQL is qualified; DAX and GQL are translated."""
    examples = []
    for path in sorted(FEWSHOTS.glob("*/fewshots.json")):
        for shot in json.loads(path.read_text(encoding="utf-8"))["fewShots"]:
            question, query = shot["question"], shot["query"]
            if path.parent.name.startswith("lakehouse-"):
                sql = re.sub(
                    r"\b(FROM|JOIN)\s+([a-z_]+)\b",
                    lambda m: f"{m[1]} {ops if m[2] in OPS_TABLES else svc}.{m[2]}",
                    query.strip().rstrip(";"),
                )
                sql = sql.replace("pending_reconciliation = 1", "pending_reconciliation = true")
            else:
                sql = TRANSLATED[question].format(ops=ops, svc=svc)
            examples.append((question, sql))
    return examples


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
    examples = [
        {"id": identifier("example", question), "question": question, "sql": sql}
        for question, sql in fabric_examples(ops, svc)
    ]
    benchmarks = [
        {
            "id": identifier("benchmark", check["name"]),
            "question": check["question"],
            "answer": [{"format": "GENIE_AGENT_BENCHMARK_ANSWER_FORMAT_SQL", "content": BENCHMARK_SQL[check["name"]].format(ops=ops, svc=svc)}],
            "evaluation_note": "Expected terms: " + ", ".join(check["expectedTerms"]),
        }
        for check in gates["isolationChecks"]
    ]
    joins = [
        {
            "id": identifier("join", name),
            "left": {"identifier": f"{catalog}.{left}", "alias": left.split(".")[1]},
            "right": {"identifier": f"{catalog}.{right}", "alias": right.split(".")[1]},
            "sql": condition,
            "comment": f"Ontology relationship {name}.",
            "relationship_type": f"GENIE_AGENT_JOIN_RELATIONSHIP_TYPE_{kind}",
        }
        for name, left, right, condition, kind in RELATIONSHIPS
    ]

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
        f"{ops}.property_daily_metrics": "Daily occupancy and room revenue inputs by property.",
        f"{svc}.action_sagas": "Read-only status of multi-step action workflows and reconciliation.",
        f"{svc}.hotel_property_kpis": "Governed OCC, ADR, RevPAR, ALOS, Room Revenue, Completed Stay Count and Dispute Rate.",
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
                "join_specs": sorted(joins, key=lambda item: item["id"]),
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
