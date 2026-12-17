"""Render the Conversational Analytics data agent spec (gcp/data_agent/agent.json).

Sources ported:
- fabric/data-agent/draft/instructions.md          -> YAML system instruction
- fabric/data-agent/topics/*.md                     -> YAML additional_descriptions (no native Topics)
- fabric/data-agent/schema-descriptions.json        -> table and column descriptions
- fabric/data-agent/draft/Files/Config/draft/*      -> 42 exampleQueries (GoogleSQL)
- fabric/data-agent/draft/quality-gates.json        -> glossary aliases (requiredAcronyms)
- databricks/build_genie.py                         -> table notes, 8 join relationships, KPI ports
- gcp/semantic/measures.json                        -> governed measure formulas (hotel_semantic views)

The committed agent.json uses the PROJECT_ID placeholder; deploy.py renders it with the real
project from gcp/config.json at request time so no project ID is committed.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import yaml

from gcp.data_agent.common import DEFAULT_AGENT_ID, PLACEHOLDER_PROJECT, ROOT, load_config

FABRIC = ROOT / "fabric/data-agent"
DRAFT = FABRIC / "draft/instructions.md"
GATES = FABRIC / "draft/quality-gates.json"
TOPICS = FABRIC / "topics"
DESCRIPTIONS = FABRIC / "schema-descriptions.json"
FEWSHOTS = FABRIC / "draft/Files/Config/draft"
MEASURES = ROOT / "gcp/semantic/measures.json"
SEMANTIC_VIEWS = ROOT / "gcp/semantic/sql/views"
OUTPUT = Path(__file__).with_name("agent.json")
BUSINESS_DATE = "2026-11-08"
MAX_BILLED_BYTES = str(10 * 1024**3)

# Same split as databricks/build_genie.py OPS_TABLES and gcp/load/bq_specs.py OPERATIONS_TABLES.
OPS_TABLES = ("properties", "room_types", "rooms", "amenities", "property_amenities",
              "daily_inventory", "daily_rates", "property_daily_metrics", "outlets", "rate_plans",
              "maintenance_requests", "work_orders")
SVC_TABLES = ("guests", "reservations", "reservation_guests", "stays", "room_assignments",
              "restaurant_reservations", "folios", "folio_transactions", "payments", "adjustments",
              "billing_disputes", "special_requests", "action_confirmations", "idempotency_records",
              "audit_events", "action_sagas")
AGG_TABLES = ("agg_property_kpis_daily", "agg_booking_pace_daily", "agg_restaurant_daily",
              "agg_disputes_daily", "agg_requests_daily", "agg_maintenance_response_daily")
SEMANTIC_VIEW_NAMES = ("hotel_property_kpis", "hotel_booking_kpis", "hotel_restaurant_kpis",
                       "hotel_dispute_kpis", "hotel_request_kpis", "hotel_maintenance_kpis")

# Genie table notes (databricks/build_genie.py build()), keyed by table name.
TABLE_NOTES = {
    "properties": "Authoritative property name, facilities, parking, transport, and pool hours. Join by property_id.",
    "rooms": "Authoritative physical room inventory. Join to stays by room_id.",
    "room_types": "Room type details. Join to rooms and reservations by room_type_id.",
    "daily_inventory": "Room-type inventory by property and service date.",
    "daily_rates": "Room-type prices and rate plans by property and service date.",
    "outlets": "Authoritative outlet details. Join to restaurant reservations by outlet_id.",
    "maintenance_requests": "Authoritative maintenance cases. The stay_id link is the stay that triggered the request.",
    "work_orders": "Maintenance work orders. Join through maintenance_request_id, not property alone.",
    "guests": "Guest identity. Join by guest_id. Prefer an exact guest ID when supplied.",
    "reservations": "One row per reservation. Use the recorded room_count, not a count of stay or guest rows.",
    "stays": "Recorded stay rows, including planned rows where present. Do not invent a stay for a reservation.",
    "folios": "Authoritative guest account statements. Join to stays by stay_id.",
    "folio_transactions": "Itemized ledger rows. Join to folios by folio_id.",
    "payments": "Folio payments. Join to folios by folio_id. Card data is masked; never expose PAN or CVV.",
    "billing_disputes": "Disputed folio charges. Filter by exact folio ID and charge type if supplied.",
    "special_requests": "Guest service requests. Join to reservations by reservation_id.",
    "restaurant_reservations": "Dining reservations. Join to outlets by outlet_id.",
    "property_daily_metrics": "Daily occupancy and room revenue inputs by property.",
    "action_sagas": "Read-only status of multi-step action workflows and reconciliation.",
}

# The eight HotelOperationsOntology relationships (build_genie.RELATIONSHIPS), as
# (name, left dataset key, left table, right dataset key, right table, left col, right col).
RELATIONSHIPS = (
    ("PropertyHasRoom", "ops", "rooms", "ops", "properties", "property_id", "property_id"),
    ("GuestBookedReservation", "svc", "reservations", "svc", "guests", "guest_id", "guest_id"),
    ("ReservationResultedInStay", "svc", "stays", "svc", "reservations", "reservation_id", "reservation_id"),
    ("StayAssignedRoom", "svc", "stays", "ops", "rooms", "room_id", "room_id"),
    ("StayHasFolio", "svc", "folios", "svc", "stays", "stay_id", "stay_id"),
    ("ReservationHasSpecialRequest", "svc", "special_requests", "svc", "reservations", "reservation_id", "reservation_id"),
    ("StayTriggeredMaintenanceRequest", "ops", "maintenance_requests", "svc", "stays", "stay_id", "stay_id"),
    ("MaintenanceRequestTracksWorkOrder", "ops", "work_orders", "ops", "maintenance_requests",
     "maintenance_request_id", "maintenance_request_id"),
)

# Fabric DAX (semantic model) and GQL (graph) few-shots rewritten as GoogleSQL. Same question keys
# as databricks/build_genie.py TRANSLATED. KPI-by-property queries start from the authoritative
# properties roster so zero-activity hotels are preserved; measure formulas follow measures.json.
_PROP_KPI = "FROM `{ops}.properties` AS p LEFT JOIN `{sem}.hotel_property_kpis` AS k USING (property_id) GROUP BY p.name ORDER BY p.name"
TRANSLATED = {
    "What are OCC and ADR by property?":
        "SELECT p.name AS property_name, SAFE_DIVIDE(SUM(k.occupied_rooms), SUM(k.sellable_rooms)) AS occ, "
        "SAFE_DIVIDE(SUM(k.room_revenue), SUM(k.occupied_rooms)) AS adr " + _PROP_KPI,
    "How are cancellation rate and no-show rate trending by day?":
        "SELECT service_date, SAFE_DIVIDE(SUM(cancelled_bookings), SUM(total_reservations)) AS cancellation_rate, "
        "SAFE_DIVIDE(SUM(no_show_bookings), SUM(total_reservations)) AS no_show_rate "
        "FROM `{sem}.hotel_booking_kpis` GROUP BY service_date ORDER BY service_date",
    "What is RevPAR by property?":
        "SELECT p.name AS property_name, SAFE_DIVIDE(SUM(k.room_revenue), SUM(k.sellable_rooms)) AS revpar " + _PROP_KPI,
    "What is average length of stay by property?":
        "SELECT p.name AS property_name, SAFE_DIVIDE(SUM(k.room_nights), SUM(k.completed_stays)) AS alos " + _PROP_KPI,
    "Show room revenue by service date.":
        "SELECT service_date, SUM(room_revenue) AS room_revenue FROM `{sem}.hotel_property_kpis` "
        "GROUP BY service_date ORDER BY service_date",
    "Compare occupancy and RevPAR over time.":
        "SELECT service_date, SAFE_DIVIDE(SUM(occupied_rooms), SUM(sellable_rooms)) AS occ, "
        "SAFE_DIVIDE(SUM(room_revenue), SUM(sellable_rooms)) AS revpar FROM `{sem}.hotel_property_kpis` "
        "GROUP BY service_date ORDER BY service_date",
    "Compare cancellation rate by booking channel.":
        "SELECT channel, SAFE_DIVIDE(SUM(cancelled_bookings), SUM(total_reservations)) AS cancellation_rate "
        "FROM `{sem}.hotel_booking_kpis` GROUP BY channel ORDER BY channel",
    "Compare no-show rate by booking channel.":
        "SELECT channel, SAFE_DIVIDE(SUM(no_show_bookings), SUM(total_reservations)) AS no_show_rate "
        "FROM `{sem}.hotel_booking_kpis` GROUP BY channel ORDER BY channel",
    "Show governed maintenance response hours by property.":
        "SELECT p.name AS property_name, SAFE_DIVIDE(AVG(m.avg_response_minutes), 60) AS maintenance_response_hours "
        "FROM `{ops}.properties` AS p LEFT JOIN `{sem}.hotel_maintenance_kpis` AS m USING (property_id) "
        "GROUP BY p.name ORDER BY p.name",
    "Show occupancy, rate, and revenue KPIs together.":
        "SELECT SAFE_DIVIDE(SUM(occupied_rooms), SUM(sellable_rooms)) AS occ, "
        "SAFE_DIVIDE(SUM(room_revenue), SUM(occupied_rooms)) AS adr, "
        "SAFE_DIVIDE(SUM(room_revenue), SUM(sellable_rooms)) AS revpar, SUM(room_revenue) AS room_revenue "
        "FROM `{sem}.hotel_property_kpis`",
    "What is the chainwide Completed Stay Count?":
        "SELECT SUM(completed_stays) AS completed_stay_count FROM `{sem}.hotel_property_kpis`",
    "Trace a guest stay from reservation to room and property.":
        "SELECT g.guest_id, r.reservation_id, s.stay_id, rm.room_id, p.property_id, p.name "
        "FROM `{svc}.guests` AS g JOIN `{svc}.reservations` AS r ON r.guest_id = g.guest_id "
        "JOIN `{svc}.stays` AS s ON s.reservation_id = r.reservation_id "
        "JOIN `{ops}.rooms` AS rm ON rm.room_id = s.room_id "
        "JOIN `{ops}.properties` AS p ON p.property_id = rm.property_id WHERE g.guest_id = 'GST-000001'",
    "Show maintenance work connected to a stay.":
        "SELECT s.stay_id, m.maintenance_request_id, m.request_type, m.status, w.work_order_id, "
        "w.status AS work_order_status FROM `{svc}.stays` AS s "
        "JOIN `{ops}.maintenance_requests` AS m ON m.stay_id = s.stay_id "
        "JOIN `{ops}.work_orders` AS w ON w.maintenance_request_id = m.maintenance_request_id "
        "WHERE s.stay_id = 'STY-0000001'",
    "Which reservations were booked by a guest?":
        "SELECT g.guest_id, r.reservation_id, r.check_in, r.check_out, r.status FROM `{svc}.guests` AS g "
        "JOIN `{svc}.reservations` AS r ON r.guest_id = g.guest_id WHERE g.guest_id = 'GST-000005'",
    "Which stay resulted from a reservation?":
        "SELECT r.reservation_id, s.stay_id, s.status FROM `{svc}.reservations` AS r "
        "JOIN `{svc}.stays` AS s ON s.reservation_id = r.reservation_id WHERE r.reservation_id = 'RES-0000001'",
    "Trace a reservation to a maintenance request.":
        "SELECT r.reservation_id, s.stay_id, m.maintenance_request_id, m.request_type, m.status "
        "FROM `{svc}.reservations` AS r JOIN `{svc}.stays` AS s ON s.reservation_id = r.reservation_id "
        "JOIN `{ops}.maintenance_requests` AS m ON m.stay_id = s.stay_id WHERE r.reservation_id = 'RES-0000002'",
    "Show guests connected to completed stays.":
        "SELECT g.guest_id, r.reservation_id, s.stay_id, s.status FROM `{svc}.guests` AS g "
        "JOIN `{svc}.reservations` AS r ON r.guest_id = g.guest_id "
        "JOIN `{svc}.stays` AS s ON s.reservation_id = r.reservation_id",
    "Show maintenance requests triggered by stays.":
        "SELECT s.stay_id, m.maintenance_request_id, m.request_type, m.status FROM `{svc}.stays` AS s "
        "JOIN `{ops}.maintenance_requests` AS m ON m.stay_id = s.stay_id",
    "Trace a guest reservation into its realized stay.":
        "SELECT g.guest_id, r.reservation_id, s.stay_id, s.status FROM `{svc}.guests` AS g "
        "JOIN `{svc}.reservations` AS r ON r.guest_id = g.guest_id "
        "JOIN `{svc}.stays` AS s ON s.reservation_id = r.reservation_id WHERE g.guest_id = 'GST-000001'",
    "Which maintenance requests relate to STY-0000001?":
        "SELECT s.stay_id, m.maintenance_request_id, m.request_type, m.status FROM `{svc}.stays` AS s "
        "JOIN `{ops}.maintenance_requests` AS m ON m.stay_id = s.stay_id WHERE s.stay_id = 'STY-0000001'",
    "Show the guest and reservation path for RES-0000001.":
        "SELECT g.guest_id, g.first_name, g.last_name, r.reservation_id, r.status FROM `{svc}.guests` AS g "
        "JOIN `{svc}.reservations` AS r ON r.guest_id = g.guest_id WHERE r.reservation_id = 'RES-0000001'",
}

# Fabric product names -> BigQuery objects, applied to Topic and instruction text.
RENAMES = (
    ("the **HotelOperations** lakehouse", "the hotel_operations dataset"),
    ("HotelOperationsModel", "the hotel_semantic governed KPI views"),
    ("HotelGuestServices", "the hotel_guest_services dataset"),
    ("HotelOperations", "the hotel_operations dataset"),
    ("native T-SQL date expressions", "GoogleSQL DATE literals"),
    ("Direct Lake modeling", "the aggregate refresh"),
    ("cross-lakehouse", "cross-dataset"),
    ("lakehouse SQL sources", "BigQuery datasets"),
    ("lakehouses", "datasets"),
)


def datasets(config: dict[str, Any], project: str | None = None) -> dict[str, str]:
    project = project or config["project_id"]
    names = config["datasets"]
    return {
        "project": project,
        "ops": f"{project}.{names['operations']}",
        "svc": f"{project}.{names['guest_services']}",
        "sem": f"{project}.{names.get('semantic', 'hotel_semantic')}",
    }


def tsql_to_googlesql(query: str, ds: dict[str, str]) -> str:
    """Translate a Fabric lakehouse T-SQL few-shot into fully-qualified GoogleSQL."""
    sql = query.strip().rstrip(";").strip()
    sql = re.sub(r"CAST\('(\d{4}-\d{2}-\d{2})' AS date\)", r"DATE '\1'", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bpending_reconciliation\s*=\s*1\b", "pending_reconciliation = TRUE", sql)
    sql = re.sub(r"\bpending_reconciliation\s*=\s*0\b", "pending_reconciliation = FALSE", sql)
    return re.sub(
        r"\b(FROM|JOIN)\s+([a-z_]+)\b",
        lambda m: f"{m[1]} `{ds['ops'] if m[2] in OPS_TABLES else ds['svc']}.{m[2]}`",
        sql,
    )


def example_queries(ds: dict[str, str]) -> list[dict[str, str]]:
    """Port every Fabric Data Agent few-shot (42) to an exampleQueries entry."""
    examples = []
    for path in sorted(FEWSHOTS.glob("*/fewshots.json")):
        for shot in json.loads(path.read_text(encoding="utf-8"))["fewShots"]:
            question = shot["question"]
            if path.parent.name.startswith("lakehouse-"):
                sql = tsql_to_googlesql(shot["query"], ds)
            else:
                sql = TRANSLATED[question].format(**ds)
            examples.append({"naturalLanguageQuestion": question, "sqlQuery": sql})
    return examples


def acronyms() -> dict[str, str]:
    """Acronym compendium from instructions.md plus quality-gates requiredAcronyms (both kept, as Genie did)."""
    text = DRAFT.read_text(encoding="utf-8").split("## Acronym compendium", 1)[1]
    terms: dict[str, str] = {}
    for line in text.splitlines():
        line = re.sub(r"^\s*-\s*Organization-specific:\s*", "", line)
        for match in re.finditer(r"`([^`]+)`(?:\s+or\s+`([^`]+)`)?\s*=\s*([^;`]+?)(?=;|\s*$)", line):
            meaning = match[3].strip().rstrip(".")
            terms[match[1]] = meaning
            if match[2]:
                terms[match[2]] = meaning
    for term, meaning in json.loads(GATES.read_text(encoding="utf-8"))["requiredAcronyms"].items():
        terms.setdefault(term, meaning)
    return terms


def measures() -> list[dict[str, Any]]:
    if not MEASURES.exists():
        return []
    return json.loads(MEASURES.read_text(encoding="utf-8"))["measures"]


def glossary_terms() -> list[dict[str, Any]]:
    by_name = {m["name"].casefold(): m for m in measures()}
    terms = []
    for term, meaning in acronyms().items():
        description = meaning
        if (measure := by_name.get(term.casefold()) or by_name.get(meaning.casefold())):
            if measure["sql"].startswith("CAST(NULL"):
                description += ". Intentionally undefined in the governed model; never invent a value"
            else:
                description += f". Governed formula over hotel_semantic.{measure['view']}: {measure['sql']}"
        terms.append({"displayName": term, "description": description, "labels": [meaning]})
    for measure in measures():
        if any(t["displayName"].casefold() == measure["name"].casefold() for t in terms):
            continue
        description = f"Governed measure over hotel_semantic.{measure['view']}: {measure['sql']}"
        if measure["sql"].startswith("CAST(NULL"):
            description += ". Intentionally undefined: the underlying amounts are unavailable; never invent a value."
        terms.append({"displayName": measure["name"], "description": description})
    return terms


def _topic_sections(path: Path, ds: dict[str, str]) -> list[dict[str, str]]:
    text = path.read_text(encoding="utf-8")
    # The one T-SQL snippet in the Topics becomes the equivalent GoogleSQL.
    text = re.sub(r"```sql\n(.*?)```",
                  lambda m: "```sql\n" + tsql_to_googlesql(m[1], ds) + "\n```", text, flags=re.S)
    sections = []
    for block in re.split(r"^## ", text, flags=re.M)[1:]:
        heading, _, body = block.partition("\n")
        sections.append({"text": f"[{path.stem} topic] {heading.strip()}: " + _rename(" ".join(body.split()))})
    return sections


def _rename(text: str) -> str:
    for old, new in RENAMES:
        text = text.replace(f"**{old}**", new).replace(old, new)
    return text.replace("the the ", "the ")


def _instruction_bullets(section: str) -> list[str]:
    text = DRAFT.read_text(encoding="utf-8")
    body = text.split(f"## {section}", 1)[1].split("\n## ", 1)[0]
    bullets = [" ".join(item.split()) for item in re.split(r"^- ", body, flags=re.M)[1:]]
    return [_rename(item) for item in bullets]


def system_instruction(ds: dict[str, str]) -> str:
    """YAML system instruction following the documented template keys."""
    ops, svc, sem = ds["ops"], ds["svc"], ds["sem"]
    routing = _instruction_bullets("Source routing")
    # Fabric ontology bullet -> BigQuery: the property graph is optional; joins use documented keys.
    routing = [b for b in routing if not b.startswith("Ontology context")] + [
        "A BigQuery property graph may be attached, but answer record traversals with explicit SQL "
        "joins on the documented keys. Do not claim ontology, GQL or graph execution unless a graph "
        "query actually ran."
    ]
    synthesis = [b.replace("`ops_` shortcut aliases", "`ops_` shortcut views")
                 for b in _instruction_bullets("Cross-source synthesis")]
    doc = [
        {"system_instruction": (
            "You are the read-only hotel operations data agent for a synthetic 20-property hotel "
            f"chain. Answer from BigQuery: `{ops}` is the authority for property, room, rate, outlet, "
            f"maintenance and work-order data; `{svc}` is the authority for guest, reservation, stay, "
            f"folio, payment, dispute, request and reconciliation records and holds the curated agg_ "
            f"daily facts; `{sem}` holds the governed KPI views (the Fabric HotelOperationsModel "
            "equivalent). Cite the actual tables or views you queried. Never modify data."
        )},
        {"tables": [
            {"table": {"name": f"{sem}.{m_view}", "fields": [
                {"field": {"name": m["name"], "aggregations": [m["sql"]]}}
                for m in measures() if m["view"] == m_view
            ]}}
            for m_view in SEMANTIC_VIEW_NAMES if any(m["view"] == m_view for m in measures())
        ] + [{"relationships": [
            {"relationship": {
                "name": name,
                "description": f"Ontology relationship {name} (HotelOperationsOntology). Many {left} rows per {right} row.",
                "relationship_type": "many-to-one",
                "join_type": "left",
                "left_table": f"{ds[lk]}.{left}",
                "right_table": f"{ds[rk]}.{right}",
                "relationship_columns": [{"left_column": lc, "right_column": rc}],
            }}
            for name, lk, left, rk, right, lc, rc in RELATIONSHIPS
        ]}]},
        {"additional_descriptions": [
            *({"text": f"Source routing: {b}"} for b in routing),
            *({"text": f"Cross-source synthesis: {b}"} for b in synthesis),
            {"text": (
                f"Temporal rules: the fixed business reference date is {BUSINESS_DATE}. Past completed, "
                f"departed, no-show or cancelled reservations require check_out < DATE '{BUSINESS_DATE}'; "
                f"future or arriving reservations require check_in > DATE '{BUSINESS_DATE}'; in-house "
                "stays span the boundary strictly. Exclude boundary-date records from both past and "
                "future. Report stored room_count. Use exact identifiers and explicit joins for "
                "traversals, and state where links end (for example a reservation with no stay)."
            )},
            {"text": (
                "Governed KPIs: use the hotel_semantic views with the formulas in the tables section "
                "(SAFE_DIVIDE of sums, never an average of daily ratios). For chain-wide or by-property "
                f"breakdowns start from `{ops}.properties` and LEFT JOIN facts so zero-activity hotels "
                "remain. Monetary amounts are in each property's own currency (eight currencies); a raw "
                "cross-currency sum is not a normalized total and must never be labelled USD. Food and "
                "Beverage Revenue and TRevPAR are intentionally undefined; say so rather than invent them."
            )},
            {"text": (
                "Read-only guardrails (port of the Fabric mutation guardrails): this agent only runs "
                "SELECT queries. Never generate INSERT, UPDATE, DELETE, MERGE, DDL or procedure calls, "
                "and never claim a booking, refund, adjustment, cancellation or work order was created "
                "or changed. Writes belong to the authorized hotel servicing agent, which requires typed "
                "parameters, an idempotency key, an explicit confirmation ID and an expected record "
                "version. Surface pending_reconciliation states rather than implying a distributed "
                "transaction succeeded."
            )},
            {"text": (
                "Privacy: never return full card numbers (PAN), CVV, payment tokens or guest email "
                "addresses; card_mask is the only card reference you may show. Only return guest "
                "personal details for the exact guest or reservation identifier the user supplied, and "
                "never list other guests' records to answer a question about one guest or property."
            )},
            *_topic_sections(TOPICS / "hotel-guest-services.md", ds),
            *_topic_sections(TOPICS / "hotel-operations.md", ds),
        ]},
    ]
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=10_000)


def _schema_columns() -> dict[str, list[tuple[str, str, str]]]:
    """(name, type, mode) per base table from the data-load worker's specs, when importable."""
    try:
        from gcp.load.bq_specs import build_specs
    except Exception:  # pragma: no cover - the load package is owned by another worker
        return {}
    return {
        name: [(c.name, c.type, "NULLABLE" if c.nullable else "REQUIRED") for c in spec.columns]
        for name, spec in build_specs().items()
    }


def view_descriptions() -> dict[str, str]:
    found = {}
    for path in sorted(SEMANTIC_VIEWS.glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        name = re.search(r"VIEW `[^`]*\.(\w+)`", text)
        desc = re.search(r'description\s*=\s*"([^"]+)"', text)
        if name:
            found[name[1]] = desc[1] if desc else ""
    return found


def table_references(ds: dict[str, str], live_schemas: dict[str, list[dict]] | None = None) -> list[dict]:
    """BigQuery tableReferences with Fabric descriptions. live_schemas overrides offline columns."""
    descriptions = json.loads(DESCRIPTIONS.read_text(encoding="utf-8"))
    columns = _schema_columns()
    project = ds["project"]
    refs = []

    def add(dataset_fqn: str, table: str, description: str):
        dataset = dataset_fqn.split(".", 1)[1]
        schema: dict[str, Any] = {"description": description}
        fields = (live_schemas or {}).get(f"{dataset}.{table}")
        if fields is None and table in columns:
            fields = [{"name": n, "type": t, "mode": m} for n, t, m in columns[table]]
        if fields:
            for field in fields:
                if field["name"] in descriptions["columns"]:
                    field["description"] = descriptions["columns"][field["name"]]
            schema["fields"] = fields
        refs.append({"projectId": project, "datasetId": dataset, "tableId": table, "schema": schema})

    for table in OPS_TABLES:
        add(ds["ops"], table, " ".join(filter(None, [descriptions["tables"].get(table), TABLE_NOTES.get(table)])))
    for table in SVC_TABLES + AGG_TABLES:
        add(ds["svc"], table, " ".join(filter(None, [descriptions["tables"].get(table), TABLE_NOTES.get(table)])))
    for view, description in (view_descriptions() or {v: "" for v in SEMANTIC_VIEW_NAMES}).items():
        add(ds["sem"], view, description or f"Governed KPI view {view}.")
    return refs


def build(config: dict[str, Any], project: str | None = None, *, live_schemas=None,
          graph: str | None = None) -> dict[str, Any]:
    ds = datasets(config, project)
    bq: dict[str, Any] = {"tableReferences": table_references(ds, live_schemas)}
    context: dict[str, Any] = {
        "systemInstruction": system_instruction(ds),
        "datasourceReferences": {"bq": bq},
        "options": {"datasource": {"bigQueryMaxBilledBytes": MAX_BILLED_BYTES},
                    "analysis": {"python": {"enabled": False}}},
        "exampleQueries": example_queries(ds),
        "glossaryTerms": glossary_terms(),
    }
    if graph:
        # gcp/graph/hotel_graph.sql creates the property graph in the semantic dataset.
        dataset = ds["sem"].split(".", 1)[1]
        bq["propertyGraphReferences"] = [{"projectId": ds["project"], "datasetId": dataset, "propertyGraphId": graph}]
    return {
        "displayName": "Hotel Operations Data Agent",
        "description": "Read-only hotel operations, guest services and governed KPI analytics (port of the "
                       "Fabric HotelOperationsAgent and Databricks Hotel Operations Genie).",
        "labels": {"workload": "hotel-parity", "source": "fabric-data-agent"},
        "dataAnalyticsAgent": {"publishedContext": context},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--project", default=PLACEHOLDER_PROJECT,
                        help="Project to render (default: placeholder so no ID is committed)")
    args = parser.parse_args()
    spec = build(load_config(), args.project)
    args.output.write_text(json.dumps({"dataAgentId": DEFAULT_AGENT_ID, **spec}, indent=2) + "\n", encoding="utf-8")
    context = spec["dataAnalyticsAgent"]["publishedContext"]
    print(json.dumps({
        "output": str(args.output.relative_to(ROOT)) if args.output.is_relative_to(ROOT) else str(args.output),
        "tables": len(context["datasourceReferences"]["bq"]["tableReferences"]),
        "exampleQueries": len(context["exampleQueries"]),
        "glossaryTerms": len(context["glossaryTerms"]),
        "systemInstructionChars": len(context["systemInstruction"]),
        "bytes": len(json.dumps(spec)),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
