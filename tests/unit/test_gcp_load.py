"""Offline tests for the BigQuery loader in gcp/load (no GCP calls)."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "gcp/load"))

import bq_loader  # noqa: E402
import bq_specs  # noqa: E402
import local_expectations  # noqa: E402

CONFIG = json.loads((REPO / "gcp/config.example.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def specs():
    return bq_specs.build_specs()


def test_specs_cover_all_tables_and_split_by_dataset(specs):
    assert len(specs) == 28
    ops = {n for n, s in specs.items() if s.dataset == bq_specs.OPERATIONS}
    gs = {n for n, s in specs.items() if s.dataset == bq_specs.GUEST_SERVICES}
    assert ops == set(bq_specs.OPERATIONS_TABLES) and len(ops) == 12
    assert gs == set(bq_specs.GUEST_SERVICES_TABLES) and len(gs) == 16
    assert set(bq_specs.SHORTCUTS) <= ops and len(bq_specs.SHORTCUTS) == 7
    for spec in specs.values():
        assert spec.primary_key, spec.name


def test_spark_contract_types_translate_to_bigquery(specs):
    columns = {c.name: c for c in specs["folios"].columns}
    assert columns["balance"].type == "NUMERIC"
    assert (columns["balance"].precision, columns["balance"].scale) == (14, 2)
    assert not columns["folio_id"].nullable
    stays = {c.name: c for c in specs["stays"].columns}
    assert stays["actual_check_out"].type == "TIMESTAMP" and stays["actual_check_out"].nullable


def test_bq_schema_staging_has_only_csv_columns(specs):
    spec = specs["reservations"]
    descriptions = bq_specs.load_descriptions()
    staging = bq_specs.bq_schema(spec, descriptions, staging=True)
    full = bq_specs.bq_schema(spec, descriptions)
    assert [f["name"] for f in staging] == [c.name for c in spec.csv_columns]
    assert len(full) > len(staging)  # mutable tables carry technical mutation columns
    rate_total = next(f for f in full if f["name"] == "rate_total")
    assert rate_total["type"] == "NUMERIC" and rate_total["mode"] == "REQUIRED"
    assert "precision" in rate_total and rate_total.get("description")


@pytest.mark.parametrize("value,kind", [
    ("guests`; DROP TABLE x; --", "table"), ("ops.guests", "table"), ("Guests", "table"),
    ("bad project", "project"), ("x", "project"), ("data-set", "dataset"), ("", "column"),
])
def test_check_identifier_rejects_unsafe_values(value, kind):
    with pytest.raises(ValueError):
        bq_specs.check_identifier(value, kind)


def test_check_identifier_accepts_valid_values():
    assert bq_specs.check_identifier("hotel-agent-demo1", "project") == "hotel-agent-demo1"
    assert bq_specs.check_identifier("hotel_test_operations", "dataset")


def test_parse_sections_and_render():
    sections = bq_loader.parse_sections("-- header\n-- @table a\nSELECT ${x}\n-- @check b\nSELECT 2\n")
    assert sections == {"a": "SELECT ${x}", "b": "SELECT 2"}
    assert bq_loader.render(sections["a"], x=1) == "SELECT 1"
    with pytest.raises(KeyError):
        bq_loader.render(sections["a"])
    with pytest.raises(ValueError):
        bq_loader.parse_sections("-- @table a\nSELECT 1\n-- @table a\nSELECT 2")


def test_sql_string_escapes_quotes_and_backslashes():
    assert bq_loader.sql_string('a"b\\c\nd') == '"a\\"b\\\\c\\nd"'


def test_labels_sql_rejects_invalid_labels():
    assert bq_loader.labels_sql({"env": "prod"}) == '[("env", "prod")]'
    with pytest.raises(ValueError):
        bq_loader.labels_sql({"Env": "prod"})
    with pytest.raises(ValueError):
        bq_loader.labels_sql({"env": 'x") --'})


def test_target_datasets():
    assert bq_loader.target_datasets(CONFIG, "test") == {
        bq_specs.OPERATIONS: "hotel_test_operations",
        bq_specs.GUEST_SERVICES: "hotel_test_guest_services"}
    with pytest.raises(ValueError):
        bq_loader.target_datasets(CONFIG, "staging")


def test_sql_files_cover_every_table_and_aggregate(specs):
    tables = bq_loader.read_sections("tables.sql")
    assert set(tables) == set(specs)
    assert set(bq_loader.read_sections("aggregates.sql")) == set(bq_specs.AGGREGATES)
    assert {"row_count", "primary_key", "foreign_key", "row_fingerprint"} <= set(
        bq_loader.read_sections("integrity_checks.sql"))


def test_table_ddl_create_guard_cluster_and_partition(specs):
    spec = specs["reservations"]
    sections = bq_loader.read_sections("tables.sql")
    select = bq_loader.table_select(spec, sections, "demo-project", "ops_ds", "0" * 8 + "-0000-4000-8000-" + "0" * 12)
    assert "${" not in select
    descriptions = bq_specs.load_descriptions()
    ddl = bq_loader.table_ddl(spec, "demo-project", "gs_ds", select, descriptions,
                              replace=False, partition=False, target="test")
    assert ddl.startswith("CREATE TABLE `demo-project.gs_ds.reservations`")
    assert "`reservation_id` STRING NOT NULL" in ddl and "CLUSTER BY" in ddl
    assert "PARTITION BY" not in ddl and '("env", "test")' in ddl
    replaced = bq_loader.table_ddl(spec, "demo-project", "gs_ds", select, descriptions,
                                   replace=True, partition=True, target="test")
    assert replaced.startswith("CREATE OR REPLACE TABLE") and "PARTITION BY `check_in`" in replaced
    with pytest.raises(ValueError):
        bq_loader.table_ddl(spec, "demo-project", "gs`ds", select, descriptions,
                            replace=False, partition=False, target="test")


def test_correlation_id_must_be_uuid():
    with pytest.raises(SystemExit):
        bq_loader.build_parser().parse_args(["load", "--correlation-id", "'; DROP TABLE x"])


def _write_source(tmp_path: Path, spec, rows: list[list[str]]) -> None:
    path = tmp_path / f"{spec.name}.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([c.name for c in spec.csv_columns])
        writer.writerows(rows)


def test_stage_checks_detect_hash_count_and_header_mismatch(tmp_path, specs):
    spec = specs["amenities"]
    subset = {"amenities": spec}
    row = ["x"] * len(spec.csv_columns)
    _write_source(tmp_path, spec, [row])
    digest = hashlib.sha256((tmp_path / "amenities.csv").read_bytes()).hexdigest()
    manifest = {"counts": {"amenities": 1}, "hashes": {"amenities": digest}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert all(r["ok"] for r in local_expectations.stage_checks(tmp_path, subset))

    manifest["counts"]["amenities"] = 2
    manifest["hashes"]["amenities"] = "0" * 64
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "amenities.csv").write_text("wrong,header\n", encoding="utf-8")
    detail = local_expectations.stage_checks(tmp_path, subset)[-1]["detail"]
    assert "sha256 mismatch" in detail and "row count mismatch" in detail and "header" in detail


def test_canonical_value_matches_bigquery_text_forms():
    assert local_expectations.canonical_value("", "STRING") == "\\N"
    assert local_expectations.canonical_value("12.50", "NUMERIC") == "12.5"
    assert local_expectations.canonical_value("1200.00", "NUMERIC") == "1200"
    assert local_expectations.canonical_value("0.00", "NUMERIC") == "0"
    assert local_expectations.canonical_value("2026-11-06T16:00:00", "TIMESTAMP") == "2026-11-06T16:00:00"


def test_row_fingerprint_is_order_independent(tmp_path, specs):
    spec = specs["amenities"]
    rows = [[f"v{i}{j}" for j in range(len(spec.csv_columns))] for i in range(3)]
    _write_source(tmp_path, spec, rows)
    first = local_expectations.row_fingerprint(tmp_path, spec)
    _write_source(tmp_path, spec, list(reversed(rows)))
    assert local_expectations.row_fingerprint(tmp_path, spec) == first
    _write_source(tmp_path, spec, rows[:2] + [rows[2][:-1] + ["changed"]])
    assert local_expectations.row_fingerprint(tmp_path, spec) != first


def test_canonical_sql_per_type(specs):
    columns = {c.name: c for c in specs["stays"].columns}
    assert bq_loader.canonical_sql(columns["actual_check_in"]).startswith(
        "IFNULL(FORMAT_TIMESTAMP('%Y-%m-%dT%H:%M:%S', `actual_check_in`, 'UTC')")
    assert bq_loader.canonical_sql(columns["stay_id"]) == 'IFNULL(`stay_id`, "\\\\N")'


def test_evaluate_compares_counts_failures_and_hashes():
    rows = [
        {"check_name": "rows:ops_properties", "scope": "gs", "failures": None, "observed": "20"},
        {"check_name": "rows:guests", "scope": "gs", "failures": None, "observed": "1"},
        {"check_name": "pk:guests", "scope": "gs", "failures": "0", "observed": "2"},
        {"check_name": "fk:x", "scope": "gs", "failures": "3", "observed": None},
        {"check_name": "hash:guests", "scope": "gs", "failures": None, "observed": "42"},
        {"check_name": "hash:rooms", "scope": "gs", "failures": None, "observed": "7"},
    ]
    results = bq_loader.evaluate(rows, {"properties": 20, "guests": 2}, {"guests": 42, "rooms": 8})
    assert [r["ok"] for r in results] == [True, False, True, False, True, False]


def test_validation_queries_render_without_placeholders(tmp_path, specs):
    data_dir = REPO / "data/generated"
    if not (data_dir / "guests.csv").is_file():
        data_dir = tmp_path
        _write_source(tmp_path, specs["guests"], [])
        with (tmp_path / "guests.csv").open("a", newline="", encoding="utf-8") as handle:
            row = {c.name: "x" for c in specs["guests"].csv_columns}
            row.update(guest_id="GST-000001", email="maria@example.com")
            csv.DictWriter(handle, fieldnames=list(row)).writerow(row)
    queries = bq_loader.build_validation_queries(
        "demo-project", bq_loader.target_datasets(CONFIG, "prod"), specs, data_dir)
    assert set(queries) == {"counts", "keys", "foreign_keys", "business", "fingerprints", "measures"}
    for sql in queries.values():
        assert "${" not in sql
    assert queries["counts"].count("AS check_name") == 28 + 6 + 7
    assert queries["keys"].count("AS check_name") == 34
    assert queries["foreign_keys"].count("AS check_name") == 15
    assert queries["business"].count("AS check_name") == 26
    assert queries["fingerprints"].count("AS check_name") == 23
