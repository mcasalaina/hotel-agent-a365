"""BigQuery table specifications derived from the checked-in Fabric contracts.

The 23 source-table schemas are parsed (not executed) from the Fabric
``initial_load.ipynb`` ``SOURCE_TABLE_SPECS`` cell, the same single source of truth
that ``databricks/build_notebook.py`` uses. The five derived tables and the
technical columns added by the initial load are declared here because the notebook
defines them as Spark transformations rather than as schema literals.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTEBOOK = ROOT / "fabric/notebooks/initial_load.ipynb"
DESCRIPTIONS = ROOT / "fabric/data-agent/schema-descriptions.json"

OPERATIONS = "operations"
GUEST_SERVICES = "guest_services"

SPARK_TO_BIGQUERY = {
    "StringType": "STRING",
    "IntegerType": "INT64",
    "LongType": "INT64",
    "BooleanType": "BOOL",
    "DateType": "DATE",
    "TimestampType": "TIMESTAMP",
    "DoubleType": "FLOAT64",
}


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool = True
    precision: int | None = None
    scale: int | None = None

    @property
    def ddl_type(self) -> str:
        if self.type == "NUMERIC" and self.precision is not None:
            return f"NUMERIC({self.precision}, {self.scale or 0})"
        return self.type


@dataclass(frozen=True)
class TableSpec:
    name: str
    dataset: str  # OPERATIONS or GUEST_SERVICES
    primary_key: tuple[str, ...]
    columns: tuple[Column, ...]
    csv_columns: tuple[Column, ...] = ()  # CSV header order; empty for derived tables
    date_columns: tuple[str, ...] = ()
    cluster_by: tuple[str, ...] = ()
    partition_by: str | None = None  # applied only with --partition (sandbox expires old partitions)

    @property
    def source_csv(self) -> bool:
        return bool(self.csv_columns)

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns)


def _spark_type(node: ast.expr) -> Column:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        raise ValueError(f"Unsupported Spark type expression: {ast.dump(node)}")
    spark_type = node.func.attr
    if spark_type == "DecimalType":
        precision, scale = (int(arg.value) for arg in node.args)  # type: ignore[attr-defined]
        return Column("", "NUMERIC", precision=precision, scale=scale)
    if spark_type not in SPARK_TO_BIGQUERY:
        raise ValueError(f"Unsupported Spark type: {spark_type}")
    return Column("", SPARK_TO_BIGQUERY[spark_type])


def _struct_fields(node: ast.expr) -> tuple[Column, ...]:
    if not (isinstance(node, ast.Call) and node.func.attr == "StructType"):  # type: ignore[attr-defined]
        raise ValueError("Expected T.StructType([...])")
    columns = []
    for item in node.args[0].elts:  # type: ignore[attr-defined]
        name_node, type_node, nullable_node = item.args
        base = _spark_type(type_node)
        columns.append(Column(name_node.value, base.type, bool(nullable_node.value),
                              base.precision, base.scale))
    return tuple(columns)


def _contract_source(notebook_path: Path = NOTEBOOK) -> str:
    notebook = json.loads(notebook_path.read_text(encoding="utf-8"))
    cells = ["".join(cell["source"]) for cell in notebook["cells"] if cell["cell_type"] == "code"]
    (contract,) = (text for text in cells if "SOURCE_TABLE_SPECS: " in text)
    return contract


def parse_contract(notebook_path: Path = NOTEBOOK) -> tuple[dict[str, dict], dict[str, Column]]:
    """Return the raw source specs and mutable technical columns from the Fabric notebook."""
    contract = _contract_source(notebook_path)
    specs: dict[str, dict] = {}
    technical: dict[str, Column] = {}
    for node in ast.parse(contract).body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None)
        if not isinstance(target, ast.Name):
            continue
        if target.id == "SOURCE_TABLE_SPECS":
            for key, value in zip(node.value.keys, node.value.values, strict=True):  # type: ignore[union-attr]
                entry = {k.value: v for k, v in zip(value.keys, value.values, strict=True)}
                specs[key.value] = {
                    "lakehouse": entry["lakehouse"].value,
                    "primary_key": tuple(e.value for e in entry["primary_key"].elts),
                    "date_columns": tuple(e.value for e in entry["date_columns"].elts)
                    if "date_columns" in entry else (),
                    "columns": _struct_fields(entry["schema"]),
                }
        elif target.id == "MUTABLE_TECHNICAL_COLUMNS":
            for key, value in zip(node.value.keys, node.value.values, strict=True):  # type: ignore[union-attr]
                technical[key.value] = Column(key.value, _spark_type(value).type)
    if not specs or not technical:
        raise ValueError("SOURCE_TABLE_SPECS or MUTABLE_TECHNICAL_COLUMNS not found in notebook")
    return specs, technical


MUTATION_COLUMNS = ("record_version", "last_modified_at", "last_confirmation_id",
                    "pending_reconciliation", "is_fixture")
MUTABLE_TABLES = ("reservations", "restaurant_reservations", "billing_disputes",
                  "special_requests", "maintenance_requests", "work_orders")
IS_FIXTURE_TABLES = ("stays", "folios", "folio_transactions", "payments")

# Write order mirrors fabric/topology.json authoritativeTables.
OPERATIONS_TABLES = ("properties", "room_types", "rooms", "amenities", "property_amenities",
                     "daily_inventory", "daily_rates", "property_daily_metrics", "outlets",
                     "rate_plans", "maintenance_requests", "work_orders")
GUEST_SERVICES_TABLES = ("guests", "reservations", "reservation_guests", "stays",
                         "room_assignments", "restaurant_reservations", "folios",
                         "folio_transactions", "payments", "adjustments", "billing_disputes",
                         "special_requests", "action_confirmations", "idempotency_records",
                         "audit_events", "action_sagas")

# Fabric HotelGuestServices OneLake shortcuts (fabric/topology.json, databricks/deploy.py).
SHORTCUTS = ("properties", "room_types", "daily_inventory", "outlets", "maintenance_requests",
             "property_daily_metrics", "work_orders")

CLUSTERING = {
    "properties": ("property_id",),
    "room_types": ("property_id",),
    "rooms": ("property_id", "room_type_id"),
    "property_amenities": ("property_id",),
    "daily_inventory": ("property_id", "service_date"),
    "daily_rates": ("property_id", "service_date"),
    "property_daily_metrics": ("property_id", "service_date"),
    "outlets": ("property_id",),
    "rate_plans": ("property_id",),
    "maintenance_requests": ("property_id", "stay_id"),
    "work_orders": ("property_id", "maintenance_request_id"),
    "guests": ("guest_id",),
    "reservations": ("property_id", "check_in", "guest_id"),
    "reservation_guests": ("reservation_id",),
    "stays": ("property_id", "reservation_id"),
    "room_assignments": ("property_id", "stay_id"),
    "restaurant_reservations": ("property_id", "outlet_id"),
    "folios": ("property_id", "stay_id"),
    "folio_transactions": ("folio_id",),
    "payments": ("folio_id",),
    "adjustments": ("folio_id",),
    "billing_disputes": ("folio_id",),
    "special_requests": ("reservation_id",),
}

PARTITIONING = {
    "daily_inventory": "service_date",
    "daily_rates": "service_date",
    "property_daily_metrics": "service_date",
    "reservations": "check_in",
}

DERIVED_PRIMARY_KEYS = {
    "rate_plans": ("property_id", "rate_plan"),
    "reservation_guests": ("reservation_guest_id",),
    "room_assignments": ("room_assignment_id",),
    "adjustments": ("adjustment_id",),
    "action_sagas": ("saga_id",),
}

# Ontology foreign keys (databricks/ontology.sql, Fabric HotelOperationsOntology):
# (name, child table, child column, parent table, parent column)
ONTOLOGY_FOREIGN_KEYS = (
    ("property_has_room", "rooms", "property_id", "properties", "property_id"),
    ("guest_booked_reservation", "reservations", "guest_id", "guests", "guest_id"),
    ("reservation_resulted_in_stay", "stays", "reservation_id", "reservations", "reservation_id"),
    ("stay_assigned_room", "stays", "room_id", "rooms", "room_id"),
    ("stay_has_folio", "folios", "stay_id", "stays", "stay_id"),
    ("reservation_has_special_request", "special_requests", "reservation_id", "reservations",
     "reservation_id"),
    ("stay_triggered_maintenance_request", "maintenance_requests", "stay_id", "stays", "stay_id"),
    ("maintenance_request_tracks_work_order", "work_orders", "maintenance_request_id",
     "maintenance_requests", "maintenance_request_id"),
)

# Additional referential checks performed by the Fabric initial load before writing.
LOAD_FOREIGN_KEYS = (
    ("room_types_property", "room_types", "property_id", "properties", "property_id"),
    ("rooms_room_type", "rooms", "room_type_id", "room_types", "room_type_id"),
    ("reservations_property", "reservations", "property_id", "properties", "property_id"),
    ("reservations_room_type", "reservations", "room_type_id", "room_types", "room_type_id"),
    ("restaurant_reservations_outlet", "restaurant_reservations", "outlet_id", "outlets",
     "outlet_id"),
    ("folio_transactions_folio", "folio_transactions", "folio_id", "folios", "folio_id"),
    ("payments_folio", "payments", "folio_id", "folios", "folio_id"),
)

AGGREGATES = ("agg_property_kpis_daily", "agg_booking_pace_daily", "agg_restaurant_daily",
              "agg_disputes_daily", "agg_requests_daily", "agg_maintenance_response_daily")
AGGREGATE_KEYS = {
    "agg_property_kpis_daily": ("property_id", "service_date"),
    "agg_booking_pace_daily": ("property_id", "service_date", "channel"),
    "agg_restaurant_daily": ("property_id", "outlet_id", "service_date"),
    "agg_disputes_daily": ("property_id", "service_date", "dispute_type"),
    "agg_requests_daily": ("property_id", "service_date", "request_type"),
    "agg_maintenance_response_daily": ("property_id", "service_date", "request_type"),
}


def _c(name: str, type_: str, nullable: bool = True) -> Column:
    return Column(name, type_, nullable)


def _mutation(technical: dict[str, Column]) -> tuple[Column, ...]:
    return tuple(technical[name] for name in MUTATION_COLUMNS)


def build_specs(notebook_path: Path = NOTEBOOK) -> dict[str, TableSpec]:
    """Return all 28 authoritative table specs keyed by table name, in topology order."""
    source, technical = parse_contract(notebook_path)
    columns: dict[str, tuple[Column, ...]] = {name: spec["columns"] for name, spec in source.items()}
    is_fixture = (technical["is_fixture"],)
    for name in MUTABLE_TABLES:
        columns[name] = columns[name] + _mutation(technical)
    for name in IS_FIXTURE_TABLES:
        columns[name] = columns[name] + is_fixture
    columns["action_confirmations"] += (
        _c("idempotency_key", "STRING"), _c("expected_record_version", "INT64"),
        _c("correlation_id", "STRING"), _c("notebook_name", "STRING"),
        _c("result_json", "STRING"), _c("pending_reconciliation", "BOOL"))
    columns["idempotency_records"] += (
        _c("confirmation_id", "STRING"), _c("request_hash", "STRING"),
        _c("status", "STRING"), _c("notebook_name", "STRING"))
    columns["audit_events"] += (
        _c("confirmation_id", "STRING"), _c("idempotency_key", "STRING"),
        _c("payload_json", "STRING"))

    src = {name: {c.name: c for c in cols} for name, cols in columns.items()}
    columns["rate_plans"] = tuple(src["daily_rates"][n] for n in ("property_id", "rate_plan", "currency"))
    columns["reservation_guests"] = (
        _c("reservation_guest_id", "STRING", False), src["reservations"]["reservation_id"],
        src["reservations"]["guest_id"], _c("relationship_type", "STRING", False),
    ) + _mutation(technical)
    columns["room_assignments"] = (
        Column("room_assignment_id", "STRING", False), src["stays"]["stay_id"],
        src["stays"]["room_id"], src["stays"]["property_id"],
        Column("assigned_at", "TIMESTAMP", False), Column("released_at", "TIMESTAMP", True),
    ) + _mutation(technical)
    ftx = src["folio_transactions"]
    columns["adjustments"] = (
        Column("adjustment_id", "STRING", False), ftx["folio_id"], ftx["amount"], ftx["currency"],
        Column("adjusted_at", "TIMESTAMP", False), Column("reason", "STRING", False),
    ) + _mutation(technical)
    columns["action_sagas"] = (
        _c("saga_id", "STRING", False), _c("action_type", "STRING", False),
        _c("confirmation_id", "STRING", False), _c("guest_services_entity_id", "STRING"),
        _c("operations_entity_id", "STRING"), _c("state", "STRING", False),
        _c("pending_reconciliation", "BOOL", False), _c("created_at", "TIMESTAMP", False),
        _c("updated_at", "TIMESTAMP", False), _c("details_json", "STRING"),
    )

    specs: dict[str, TableSpec] = {}
    for dataset, names in ((OPERATIONS, OPERATIONS_TABLES), (GUEST_SERVICES, GUEST_SERVICES_TABLES)):
        for name in names:
            raw = source.get(name)
            if raw is not None and raw["lakehouse"] != dataset:
                raise ValueError(f"{name} lakehouse {raw['lakehouse']} disagrees with topology")
            specs[name] = TableSpec(
                name=name,
                dataset=dataset,
                primary_key=raw["primary_key"] if raw else DERIVED_PRIMARY_KEYS[name],
                columns=columns[name],
                csv_columns=raw["columns"] if raw else (),
                date_columns=raw["date_columns"] if raw else (),
                cluster_by=CLUSTERING.get(name, ()),
                partition_by=PARTITIONING.get(name),
            )
    if set(source) - set(specs):
        raise ValueError(f"Unplaced source tables: {sorted(set(source) - set(specs))}")
    for spec in specs.values():
        missing = set(spec.primary_key + spec.cluster_by) - set(spec.column_names)
        if missing:
            raise ValueError(f"{spec.name} key/cluster columns missing: {sorted(missing)}")
    return specs


def load_descriptions(path: Path = DESCRIPTIONS) -> dict[str, dict[str, str]]:
    return json.loads(path.read_text(encoding="utf-8"))


def bq_schema(spec: TableSpec, descriptions: dict[str, dict[str, str]] | None = None,
              *, staging: bool = False) -> list[dict[str, object]]:
    """Return a bq JSON schema. Staging schemas include only CSV columns."""
    cols = spec.csv_columns if staging else spec.columns
    out = []
    for column in cols:
        item: dict[str, object] = {
            "name": column.name,
            "type": column.type,
            "mode": "NULLABLE" if column.nullable else "REQUIRED",
        }
        if column.precision is not None:
            item["precision"] = str(column.precision)
            item["scale"] = str(column.scale or 0)
        if descriptions and column.name in descriptions["columns"]:
            item["description"] = descriptions["columns"][column.name]
        out.append(item)
    return out


IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,127}")
DATASET = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,1023}")
PROJECT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


def check_identifier(value: str, kind: str = "table") -> str:
    pattern = {"table": IDENTIFIER, "column": IDENTIFIER, "dataset": DATASET,
               "project": PROJECT}[kind]
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid BigQuery {kind} identifier: {value!r}")
    return value
