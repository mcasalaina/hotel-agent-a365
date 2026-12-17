"""Expected row counts and measures computed locally from the generated CSVs.

These are independent of BigQuery: ``validate`` compares the live tables against them, so a
match proves the BigQuery port (types, joins, date truncation) reproduces the source exactly.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Iterator

from bq_specs import TableSpec

# Parity figures recorded in databricks/README.md "Verified parity" (Fabric == Databricks).
REFERENCE_MEASURES = {
    "completed_stays": "117539",
    "occupancy_pct": "73.2625",
    "room_revenue": "2787383441.99",
    "disputes": "2005",
    "requests": "37808",
    "restaurant_covers": "115434",
    "future_bookings": "141634",
    "booked_revenue": "2953315536.40",
}


def read_manifest(data_dir: Path) -> dict:
    path = data_dir / "manifest.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found; run scripts/generate_hotel_data.py --scale full --output {data_dir}")
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def iter_rows(data_dir: Path, table: str) -> Iterator[dict[str, str]]:
    with (data_dir / f"{table}.csv").open(newline="", encoding="utf-8") as handle:
        yield from csv.DictReader(handle)


def csv_header_and_count(path: Path) -> tuple[list[str], int]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        return header, sum(1 for _ in reader)


def stage_checks(data_dir: Path, specs: dict[str, TableSpec]) -> list[dict[str, object]]:
    """Verify every source CSV against the manifest hash, count and the table spec header."""
    manifest = read_manifest(data_dir)
    sources = {name for name, spec in specs.items() if spec.source_csv}
    results: list[dict[str, object]] = []
    manifest_tables = set(manifest["counts"])
    results.append({
        "check": "manifest_table_set", "expected": len(sources), "observed": len(manifest_tables),
        "ok": manifest_tables == sources and set(manifest["hashes"]) == sources,
        "detail": "" if manifest_tables == sources else
        f"missing={sorted(sources - manifest_tables)} extra={sorted(manifest_tables - sources)}",
    })
    for name in sorted(sources & manifest_tables):
        path = data_dir / f"{name}.csv"
        if not path.is_file():
            results.append({"check": f"{name}.csv", "expected": "file", "observed": "missing",
                            "ok": False, "detail": str(path)})
            continue
        digest = sha256_file(path)
        header, count = csv_header_and_count(path)
        expected_header = [c.name for c in specs[name].csv_columns]
        problems = []
        if digest != manifest["hashes"][name]:
            problems.append("sha256 mismatch")
        if count != int(manifest["counts"][name]):
            problems.append("row count mismatch")
        if header != expected_header:
            problems.append(f"header {header} != spec {expected_header}")
        results.append({"check": f"{name}.csv", "expected": int(manifest["counts"][name]),
                        "observed": count, "ok": not problems, "detail": "; ".join(problems)})
    return results


NULL_TOKEN = "\\N"
FIELD_SEPARATOR = "\x1f"


def canonical_value(value: str, column_type: str) -> str:
    """Render a CSV cell the way integrity_checks.sql `row_fingerprint` renders the loaded value."""
    if value == "":
        return NULL_TOKEN
    if column_type == "NUMERIC":
        number = Decimal(value)
        return "0" if number == 0 else format(number.normalize(), "f")
    return value


def row_fingerprint(data_dir: Path, spec: TableSpec) -> int:
    """XOR of the first 60 bits of SHA-256 over each canonical CSV row (order independent)."""
    fingerprint = 0
    for row in iter_rows(data_dir, spec.name):
        text = FIELD_SEPARATOR.join(canonical_value(row[c.name], c.type) for c in spec.csv_columns)
        fingerprint ^= int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:15], 16)
    return fingerprint


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def expected_values(data_dir: Path) -> dict[str, dict[str, object]]:
    """Return expected counts for the 28 tables and 6 aggregates plus headline measures."""
    manifest = read_manifest(data_dir)
    tables: dict[str, object] = {name: int(count) for name, count in manifest["counts"].items()}

    tables["rate_plans"] = len({(r["property_id"], r["rate_plan"], r["currency"])
                                for r in iter_rows(data_dir, "daily_rates")})
    tables["reservation_guests"] = tables["reservations"]
    tables["room_assignments"] = tables["stays"]
    tables["adjustments"] = sum(1 for r in iter_rows(data_dir, "folio_transactions")
                                if r["transaction_type"] == "adjustment")
    tables["action_sagas"] = 0

    pdm_keys = set()
    room_revenue = Decimal(0)
    occupied = sellable = 0
    for r in iter_rows(data_dir, "property_daily_metrics"):
        pdm_keys.add((r["property_id"], r["service_date"]))
        room_revenue += Decimal(r["room_revenue"])
        occupied += int(r["occupied_rooms"])
        sellable += int(r["sellable_rooms"])
    completed_stays = sum(1 for r in iter_rows(data_dir, "stays")
                          if r["status"] == "completed"
                          and (r["property_id"], r["actual_check_in"][:10]) in pdm_keys)

    booking_keys = set()
    future = 0
    booked_revenue = Decimal(0)
    reservation_property = {}
    for r in iter_rows(data_dir, "reservations"):
        booking_keys.add((r["property_id"], r["check_in"], r["channel"]))
        future += r["status"] == "future"
        booked_revenue += Decimal(r["rate_total"])
        reservation_property[r["reservation_id"]] = r["property_id"]

    restaurant_keys = set()
    covers = 0
    for r in iter_rows(data_dir, "restaurant_reservations"):
        restaurant_keys.add((r["property_id"], r["outlet_id"], r["reservation_at"][:10]))
        covers += int(r["party_size"])

    folio_property = {r["folio_id"]: r["property_id"] for r in iter_rows(data_dir, "folios")}
    dispute_keys = set()
    disputes = 0
    for r in iter_rows(data_dir, "billing_disputes"):
        if r["folio_id"] in folio_property:
            dispute_keys.add((folio_property[r["folio_id"]], r["opened_at"][:10], r["dispute_type"]))
            disputes += 1

    request_keys = set()
    requests = 0
    for r in iter_rows(data_dir, "special_requests"):
        if r["reservation_id"] in reservation_property:
            request_keys.add((reservation_property[r["reservation_id"]], r["requested_at"][:10],
                              r["request_type"]))
            requests += 1

    work_orders = Counter(r["maintenance_request_id"] for r in iter_rows(data_dir, "work_orders"))
    maintenance_keys = set()
    maintenance_rows = 0
    for r in iter_rows(data_dir, "maintenance_requests"):
        maintenance_keys.add((r["property_id"], r["reported_at"][:10], r["request_type"]))
        maintenance_rows += max(1, work_orders[r["maintenance_request_id"]])

    aggregates = {
        "agg_property_kpis_daily": len(pdm_keys),
        "agg_booking_pace_daily": len(booking_keys),
        "agg_restaurant_daily": len(restaurant_keys),
        "agg_disputes_daily": len(dispute_keys),
        "agg_requests_daily": len(request_keys),
        "agg_maintenance_response_daily": len(maintenance_keys),
    }
    measures = {
        "completed_stays": str(completed_stays),
        "occupancy_pct": str(_round(Decimal(100 * occupied) / Decimal(sellable), 4)),
        "room_revenue": str(room_revenue),
        "disputes": str(disputes),
        "requests": str(requests),
        "restaurant_covers": str(covers),
        "future_bookings": str(future),
        "booked_revenue": str(booked_revenue),
        "maintenance_requests": str(maintenance_rows),
    }
    return {"tables": tables, "aggregates": aggregates, "measures": measures}
