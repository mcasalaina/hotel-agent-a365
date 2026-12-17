"""Load the synthetic hotel estate into BigQuery and prove row-level parity.

Subcommands: datasets, stage, load, views, aggregates, validate, reset (see README.md).
Uses the ``bq`` CLI (subprocess) and the Python standard library only, and works on a
BigQuery sandbox project (no billing): loads, DDL and CREATE TABLE AS SELECT only, no DML.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from string import Template

import local_expectations
from bq_specs import (AGGREGATE_KEYS, AGGREGATES, GUEST_SERVICES, LOAD_FOREIGN_KEYS, OPERATIONS,
                      Column, ONTOLOGY_FOREIGN_KEYS, ROOT, SHORTCUTS, TableSpec, bq_schema, build_specs,
                      check_identifier, load_descriptions)

SQL_DIR = ROOT / "gcp/sql"
DEFAULT_CONFIG = ROOT / "gcp/config.json"
DEFAULT_DATA_DIR = ROOT / "data/generated"
FIXTURES = ROOT / "data/fixtures/business_scenarios.json"
TARGETS = ("prod", "test")
LABELS = {"app": "hotel-agent", "source": "synthetic"}
DATE_START, DATE_END, TEMPORAL_BOUNDARY = "2026-05-08", "2027-06-07", "2026-11-08"
MUTATION_COLUMNS_SQL = ("1 AS record_version, CURRENT_TIMESTAMP() AS last_modified_at, "
                        "CAST(NULL AS STRING) AS last_confirmation_id, "
                        "FALSE AS pending_reconciliation, TRUE AS is_fixture")
SECTION = re.compile(r"^-- @(table|view|check|query) ([a-z_][a-z0-9_]*)\s*$", re.MULTILINE)


class BqError(RuntimeError):
    pass


# --------------------------------------------------------------------------- config & SQL

def load_config(path: Path) -> dict:
    if not path.is_file():
        raise SystemExit(f"Config {path} not found; copy gcp/config.example.json to gcp/config.json")
    config = json.loads(path.read_text(encoding="utf-8"))
    check_identifier(config["project_id"], "project")
    for key in ("operations", "guest_services", "test_operations", "test_guest_services"):
        check_identifier(config["datasets"][key], "dataset")
    if not re.fullmatch(r"[A-Za-z0-9-]+", config.get("bigquery_location", "")):
        raise ValueError("config bigquery_location is missing or invalid")
    return config


def target_datasets(config: dict, target: str) -> dict[str, str]:
    """Map the logical dataset kinds (operations, guest_services) to names for a target."""
    if target not in TARGETS:
        raise ValueError(f"Unknown target {target!r}")
    prefix = "" if target == "prod" else "test_"
    return {OPERATIONS: config["datasets"][prefix + "operations"],
            GUEST_SERVICES: config["datasets"][prefix + "guest_services"]}


def parse_sections(text: str) -> dict[str, str]:
    """Split a gcp/sql file into ``-- @kind name`` sections (body without header comments)."""
    matches = list(SECTION.finditer(text))
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end():end].strip()
        if match.group(2) in sections:
            raise ValueError(f"Duplicate SQL section {match.group(2)}")
        sections[match.group(2)] = body
    return sections


def read_sections(filename: str) -> dict[str, str]:
    return parse_sections((SQL_DIR / filename).read_text(encoding="utf-8"))


def render(sql: str, **params: object) -> str:
    """Substitute ``${name}`` placeholders; every placeholder must be supplied."""
    return Template(sql).substitute({key: str(value) for key, value in params.items()})


def sql_string(value: str) -> str:
    """Return a GoogleSQL double-quoted string literal."""
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
               .replace("\r", "\\r"))
    return f'"{escaped}"'


def labels_sql(labels: dict[str, str]) -> str:
    for key, value in labels.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", key) or not re.fullmatch(r"[a-z0-9_-]{0,63}", value):
            raise ValueError(f"Invalid label {key}={value}")
    return "[" + ", ".join(f'("{k}", "{v}")' for k, v in labels.items()) + "]"


def table_ddl(spec: TableSpec, project: str, dataset: str, select_sql: str,
              descriptions: dict[str, dict[str, str]], *, replace: bool, partition: bool,
              target: str) -> str:
    """CREATE TABLE ... (explicit typed columns) CLUSTER BY ... OPTIONS(...) AS <select>."""
    check_identifier(project, "project")
    check_identifier(dataset, "dataset")
    check_identifier(spec.name)
    column_lines = []
    for column in spec.columns:
        check_identifier(column.name, "column")
        line = f"  `{column.name}` {column.ddl_type}{'' if column.nullable else ' NOT NULL'}"
        description = descriptions["columns"].get(column.name)
        if description:
            line += f" OPTIONS(description={sql_string(description)})"
        column_lines.append(line)
    verb = "CREATE OR REPLACE TABLE" if replace else "CREATE TABLE"
    parts = [f"{verb} `{project}.{dataset}.{spec.name}` (\n" + ",\n".join(column_lines) + "\n)"]
    if partition and spec.partition_by:
        parts.append(f"PARTITION BY `{check_identifier(spec.partition_by, 'column')}`")
    if spec.cluster_by:
        parts.append("CLUSTER BY " + ", ".join(f"`{check_identifier(c, 'column')}`"
                                                for c in spec.cluster_by))
    table_description = descriptions["tables"].get(spec.name, f"Hotel {spec.name} ({spec.dataset}).")
    labels = {**LABELS, "layer": spec.dataset.replace("_", "-"), "env": target}
    parts.append(f"OPTIONS(\n  description={sql_string(table_description)},\n"
                 f"  labels={labels_sql(labels)}\n)")
    parts.append("AS\n" + select_sql)
    return "\n".join(parts)


def table_select(spec: TableSpec, sections: dict[str, str], project: str, dataset: str,
                 correlation_id: str) -> str:
    return render(sections[spec.name], project=project, dataset=dataset,
                  mutation_columns=MUTATION_COLUMNS_SQL, correlation_id=correlation_id)


def aggregate_ddl(name: str, body: str, project: str, datasets: dict[str, str], target: str) -> str:
    labels = {**LABELS, "layer": "aggregate", "env": target}
    select = render(body, project=project, gs=datasets[GUEST_SERVICES], ops=datasets[OPERATIONS])
    cluster = ", ".join(f"`{c}`" for c in AGGREGATE_KEYS[name][:4])
    description = f"Curated daily aggregate {name}, ported from the Fabric aggregate_refresh notebook."
    return (f"CREATE OR REPLACE TABLE `{project}.{datasets[GUEST_SERVICES]}.{name}`\n"
            f"CLUSTER BY {cluster}\n"
            f"OPTIONS(description={sql_string(description)}, labels={labels_sql(labels)})\nAS\n{select}")


def view_ddl(table: str, template: str, project: str, datasets: dict[str, str],
             descriptions: dict[str, dict[str, str]]) -> str:
    check_identifier(table)
    description = ("Shortcut view over the operations dataset (Fabric OneLake shortcut). "
                   + descriptions["tables"].get(table, ""))
    return render(template, project=project, gs=datasets[GUEST_SERVICES], ops=datasets[OPERATIONS],
                  table=table, description=sql_string(description.strip()))


# --------------------------------------------------------------------------- bq wrapper

class BigQuery:
    def __init__(self, project: str, location: str, bq: str = "bq", verbose: bool = False):
        self.project = check_identifier(project, "project")
        self.location = location
        self.bq = shutil.which(bq) or bq
        self.verbose = verbose

    def run(self, args: list[str], stdin: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
        command = [self.bq, f"--project_id={self.project}", f"--location={self.location}",
                   "--format=json", "--headless", *args]
        if self.verbose:
            print("+", " ".join(command), file=sys.stderr)
        result = subprocess.run(command, input=stdin, capture_output=True, text=True)
        if check and result.returncode != 0:
            raise BqError(f"bq {' '.join(args[:2])} failed: {(result.stdout + result.stderr).strip()}")
        return result

    def query(self, sql: str) -> list[dict]:
        result = self.run(["query", "--use_legacy_sql=false", "--max_rows=100000"], stdin=sql)
        text = result.stdout.strip()
        if not text or not text.startswith("["):
            return []
        return json.loads(text)

    def dataset_exists(self, dataset: str) -> bool:
        return self.run(["show", f"{self.project}:{dataset}"], check=False).returncode == 0

    def list_tables(self, dataset: str) -> dict[str, str]:
        result = self.run(["ls", "--max_results=10000", f"{self.project}:{dataset}"], check=False)
        if result.returncode != 0 or not result.stdout.strip().startswith("["):
            return {}
        return {item["tableReference"]["tableId"]: item.get("type", "TABLE")
                for item in json.loads(result.stdout)}


# --------------------------------------------------------------------------- commands

def cmd_datasets(bq: BigQuery, config: dict, targets: list[str]) -> int:
    for target in targets:
        for kind, dataset in target_datasets(config, target).items():
            if bq.dataset_exists(dataset):
                print(f"exists   {bq.project}:{dataset}")
                continue
            description = (f"Hotel {kind.replace('_', ' ')} ({target}) - synthetic demo data; "
                           "GCP analog of the Fabric Hotel{0} lakehouse.".format(
                               "Operations" if kind == OPERATIONS else "GuestServices"))
            labels = {**LABELS, "layer": kind.replace("_", "-"), "env": target}
            args = ["mk", "--dataset", f"--location={bq.location}", f"--description={description}"]
            args += [f"--label={k}:{v}" for k, v in labels.items()]
            bq.run(args + [f"{bq.project}:{dataset}"])
            print(f"created  {bq.project}:{dataset} ({bq.location})")
    return 0


def cmd_stage(data_dir: Path, specs: dict[str, TableSpec]) -> int:
    results = local_expectations.stage_checks(data_dir, specs)
    for item in results:
        print(f"{'PASS' if item['ok'] else 'FAIL'}  {item['check']:<32} expected={item['expected']!s:<8} "
              f"observed={item['observed']!s:<8} {item['detail']}")
    failed = [item for item in results if not item["ok"]]
    print(f"stage: {len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


def cmd_load(bq: BigQuery, config: dict, specs: dict[str, TableSpec], data_dir: Path, target: str,
             *, replace: bool, partition: bool, correlation_id: str, concurrency: int,
             skip_stage: bool) -> int:
    datasets = target_datasets(config, target)
    for dataset in datasets.values():
        if not bq.dataset_exists(dataset):
            raise SystemExit(f"Dataset {dataset} does not exist; run `datasets` first")
    existing = {kind: bq.list_tables(name) for kind, name in datasets.items()}
    clashes = [f"{datasets[s.dataset]}.{s.name}" for s in specs.values() if s.name in existing[s.dataset]]
    if clashes and not replace:
        raise SystemExit("Refusing to overwrite existing tables (pass --replace): " + ", ".join(clashes))
    if not skip_stage and cmd_stage(data_dir, specs):
        raise SystemExit("Source CSVs do not match the manifest; aborting load")

    descriptions = load_descriptions()
    schema_dir = data_dir / "_bq_schemas"
    schema_dir.mkdir(exist_ok=True)
    sources = [s for s in specs.values() if s.source_csv]

    def stage_one(spec: TableSpec) -> str:
        schema_path = schema_dir / f"{spec.name}.json"
        schema_path.write_text(json.dumps(bq_schema(spec, staging=True), indent=1), encoding="utf-8")
        bq.run(["load", "--source_format=CSV", "--skip_leading_rows=1", "--replace",
                "--allow_quoted_newlines", "--encoding=UTF-8", f"--schema={schema_path}",
                f"{bq.project}:{datasets[spec.dataset]}._stg_{spec.name}",
                str(data_dir / f"{spec.name}.csv")])
        return spec.name

    print(f"Loading {len(sources)} CSVs into staging tables ({target}) ...")
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        for name in pool.map(stage_one, sources):
            print(f"  staged _stg_{name}")

    sections = read_sections("tables.sql")
    missing = set(specs) - set(sections)
    if missing:
        raise SystemExit(f"gcp/sql/tables.sql is missing sections: {sorted(missing)}")
    print("Creating authoritative tables ...")
    for spec in specs.values():
        dataset = datasets[spec.dataset]
        select = table_select(spec, sections, bq.project, dataset, correlation_id)
        bq.query(table_ddl(spec, bq.project, dataset, select, descriptions, replace=replace,
                           partition=partition, target=target))
        print(f"  created {dataset}.{spec.name}")

    for spec in sources:
        bq.run(["rm", "-f", "-t", f"{bq.project}:{datasets[spec.dataset]}._stg_{spec.name}"])
    shutil.rmtree(schema_dir, ignore_errors=True)
    print(f"load: {len(specs)} tables created in {datasets[OPERATIONS]} + {datasets[GUEST_SERVICES]}")
    return 0


def cmd_views(bq: BigQuery, config: dict, target: str) -> int:
    datasets = target_datasets(config, target)
    template = read_sections("shortcut_views.sql")["ops_table"]
    descriptions = load_descriptions()
    for table in SHORTCUTS:
        bq.query(view_ddl(table, template, bq.project, datasets, descriptions))
        print(f"  view {datasets[GUEST_SERVICES]}.ops_{table} -> {datasets[OPERATIONS]}.{table}")
    return 0


def cmd_aggregates(bq: BigQuery, config: dict, target: str) -> int:
    datasets = target_datasets(config, target)
    sections = read_sections("aggregates.sql")
    for name in AGGREGATES:
        bq.query(aggregate_ddl(name, sections[name], bq.project, datasets, target))
        print(f"  aggregate {datasets[GUEST_SERVICES]}.{name}")
    return 0


def _union(parts: list[tuple[str, str, str]]) -> str:
    """UNION ALL checks; each part is (check_name, scope, sql returning failures, observed)."""
    return "\nUNION ALL\n".join(
        f"SELECT '{name}' AS check_name, '{scope}' AS scope, failures, observed FROM (\n{sql}\n)"
        for name, scope, sql in parts)


def fixture_reservation_ids(path: Path = FIXTURES) -> list[str]:
    scenarios = json.loads(path.read_text(encoding="utf-8")).get("scenarios", [])
    return sorted({s["reservation_id"] for s in scenarios
                   if str(s.get("reservation_id", "")).startswith("RES-")})


def maria_email(data_dir: Path) -> str:
    for row in local_expectations.iter_rows(data_dir, "guests"):
        if row["guest_id"] == "GST-000001":
            return row["email"]
    raise ValueError("Canonical Maria Garcia (GST-000001) missing from guests.csv")


def canonical_sql(column: Column) -> str:
    """GoogleSQL text form of a loaded column matching local_expectations.canonical_value."""
    name = f"`{check_identifier(column.name, 'column')}`"
    if column.type == "TIMESTAMP":
        text = f"FORMAT_TIMESTAMP('%Y-%m-%dT%H:%M:%S', {name}, 'UTC')"
    elif column.type == "STRING":
        text = name
    else:
        text = f"CAST({name} AS STRING)"
    return f"IFNULL({text}, {sql_string(local_expectations.NULL_TOKEN)})"


def build_validation_queries(project: str, datasets: dict[str, str], specs: dict[str, TableSpec],
                             data_dir: Path) -> dict[str, str]:
    integrity = read_sections("integrity_checks.sql")
    counts, keys, fks, hashes = [], [], [], []
    for spec in specs.values():
        dataset = datasets[spec.dataset]
        if spec.csv_columns:
            hashes.append((f"hash:{spec.name}", dataset, render(
                integrity["row_fingerprint"], project=project, dataset=dataset, table=spec.name,
                canonical_columns=", ".join(canonical_sql(c) for c in spec.csv_columns))))
        counts.append((f"rows:{spec.name}", dataset,
                       render(integrity["row_count"], project=project, dataset=dataset, table=spec.name)))
        keys.append((f"pk:{spec.name}", dataset, render(
            integrity["primary_key"], project=project, dataset=dataset, table=spec.name,
            key_columns=", ".join(f"`{c}`" for c in spec.primary_key),
            null_predicate=" OR ".join(f"`{c}` IS NULL" for c in spec.primary_key))))
    gs = datasets[GUEST_SERVICES]
    for name in AGGREGATES:
        counts.append((f"rows:{name}", gs, render(integrity["row_count"], project=project, dataset=gs, table=name)))
        key = AGGREGATE_KEYS[name]
        keys.append((f"pk:{name}", gs, render(
            integrity["primary_key"], project=project, dataset=gs, table=name,
            key_columns=", ".join(f"`{c}`" for c in key),
            null_predicate=" OR ".join(f"`{c}` IS NULL" for c in key))))
    for table in SHORTCUTS:
        counts.append((f"rows:ops_{table}", gs,
                       render(integrity["row_count"], project=project, dataset=gs, table=f"ops_{table}")))
    for kind, fk_set in (("fk", ONTOLOGY_FOREIGN_KEYS), ("load_fk", LOAD_FOREIGN_KEYS)):
        for name, child, child_col, parent, parent_col in fk_set:
            fks.append((f"{kind}:{name}", f"{child}.{child_col}->{parent}.{parent_col}", render(
                integrity["foreign_key"], project=project,
                child_dataset=datasets[specs[child].dataset], child=child, child_column=child_col,
                parent_dataset=datasets[specs[parent].dataset], parent=parent, parent_column=parent_col)))
    fixture_ids = fixture_reservation_ids()
    business = [(f"business:{name}", "fabric validation", "SELECT failures, CAST(NULL AS INT64) AS observed FROM (\n" + render(
        body, project=project, gs=gs, ops=datasets[OPERATIONS],
        boundary=f"DATE '{TEMPORAL_BOUNDARY}'", date_start=f"DATE '{DATE_START}'",
        date_end=f"DATE '{DATE_END}'", maria_email=sql_string(maria_email(data_dir)),
        fixture_reservation_ids="[" + ", ".join(sql_string(i) for i in fixture_ids) + "]",
        fixture_reservation_count=len(fixture_ids)) + "\n)")
        for name, body in read_sections("validation.sql").items()]
    measures = render(read_sections("measures.sql")["measures"], project=project, gs=gs)
    return {"counts": _union(counts), "keys": _union(keys), "foreign_keys": _union(fks),
            "business": _union(business), "fingerprints": _union(hashes),
            "measures": measures}


def evaluate(rows: list[dict], expected_counts: dict[str, int],
             expected_hashes: dict[str, int] | None = None) -> list[dict]:
    results = []
    for row in rows:
        name = row["check_name"]
        observed = None if row.get("observed") is None else int(row["observed"])
        failures = None if row.get("failures") is None else int(row["failures"])
        if name.startswith("rows:"):
            table = name[5:]
            expected = expected_counts.get(table.removeprefix("ops_"))
            ok = observed == expected
            results.append({"check": name, "scope": row["scope"], "expected": expected,
                            "observed": observed, "ok": ok})
        elif name.startswith("hash:"):
            expected = (expected_hashes or {}).get(name[5:])
            results.append({"check": name, "scope": row["scope"], "expected": expected,
                            "observed": observed, "ok": expected is not None and observed == expected})
        else:
            results.append({"check": name, "scope": row["scope"], "expected": 0,
                            "observed": failures, "ok": failures == 0, "rows": observed})
    return results


def cmd_validate(bq: BigQuery, config: dict, specs: dict[str, TableSpec], data_dir: Path,
                 target: str, json_out: Path | None) -> int:
    datasets = target_datasets(config, target)
    expected = local_expectations.expected_values(data_dir)
    expected_counts = {**expected["tables"], **expected["aggregates"]}
    queries = build_validation_queries(bq.project, datasets, specs, data_dir)
    expected_hashes = {name: local_expectations.row_fingerprint(data_dir, spec)
                       for name, spec in specs.items() if spec.csv_columns}
    results: list[dict] = []
    for group in ("counts", "keys", "foreign_keys", "business", "fingerprints"):
        results += evaluate(bq.query(queries[group]), expected_counts, expected_hashes)
    measures_row = bq.query(queries["measures"])[0]
    for name, local in expected["measures"].items():
        observed = measures_row.get(name)
        reference = local_expectations.REFERENCE_MEASURES.get(name)
        ok = observed is not None and _decimal_eq(observed, local) and (
            reference is None or _decimal_eq(observed, reference))
        results.append({"check": f"measure:{name}", "scope": "aggregates",
                        "expected": local if reference is None else f"{local} (ref {reference})",
                        "observed": observed, "ok": ok})
    expected_checks = (2 * (len(specs) + len(AGGREGATES)) + len(SHORTCUTS)
                       + len(ONTOLOGY_FOREIGN_KEYS) + len(LOAD_FOREIGN_KEYS)
                       + len(read_sections("validation.sql")) + len(expected["measures"])
                       + len(expected_hashes))
    if len(results) != expected_checks:
        results.append({"check": "check_coverage", "scope": "validate", "expected": expected_checks,
                        "observed": len(results), "ok": False})
    width = max(len(r["check"]) for r in results)
    for r in results:
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['check']:<{width}}  {r['scope']:<30} "
              f"expected={r['expected']!s:<28} observed={r['observed']}")
    failed = [r for r in results if not r["ok"]]
    print(f"validate ({target}): {len(results) - len(failed)}/{len(results)} checks passed")
    if json_out:
        json_out.write_text(json.dumps({"target": target, "datasets": datasets, "results": results},
                                       indent=1, default=str), encoding="utf-8")
    return 1 if failed else 0


def _decimal_eq(left: object, right: object) -> bool:
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(left)) == Decimal(str(right))
    except InvalidOperation:
        return False


def cmd_reset(bq: BigQuery, config: dict, specs: dict[str, TableSpec], data_dir: Path, target: str,
              confirm: list[str], correlation_id: str, concurrency: int, partition: bool) -> int:
    datasets = target_datasets(config, target)
    if set(confirm) != set(datasets.values()):
        raise SystemExit("reset drops both datasets of the target; pass --confirm "
                         + " --confirm ".join(datasets.values()))
    for dataset in datasets.values():
        bq.run(["rm", "-r", "-f", "-d", f"{bq.project}:{dataset}"])
        print(f"dropped  {bq.project}:{dataset}")
    cmd_datasets(bq, config, [target])
    cmd_load(bq, config, specs, data_dir, target, replace=False, partition=partition,
             correlation_id=correlation_id, concurrency=concurrency, skip_stage=False)
    cmd_views(bq, config, target)
    return cmd_aggregates(bq, config, target)


# --------------------------------------------------------------------------- entry point

def correlation_id_arg(value: str) -> str:
    return str(uuid.UUID(value))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bq_loader", description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--verbose", action="store_true", help="echo bq commands to stderr")
    sub = parser.add_subparsers(dest="command", required=True)

    datasets = sub.add_parser("datasets", help="create the four datasets (idempotent)")
    datasets.add_argument("--target", choices=(*TARGETS, "all"), default="all")
    sub.add_parser("stage", help="verify generated CSV hashes, counts and headers")

    def with_target(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--target", choices=TARGETS, default="prod")
        return p

    def with_load_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--partition", action="store_true",
                       help="partition date tables (only after billing; sandbox expires partitions >60 days old)")
        p.add_argument("--correlation-id", type=correlation_id_arg, default=str(uuid.uuid4()))
        p.add_argument("--concurrency", type=int, default=4)

    load = with_target(sub.add_parser("load", help="load all 28 authoritative tables"))
    load.add_argument("--replace", action="store_true", help="overwrite existing tables")
    load.add_argument("--skip-stage", action="store_true")
    with_load_options(load)
    with_target(sub.add_parser("views", help="create the 7 ops_* shortcut views"))
    with_target(sub.add_parser("aggregates", help="create or replace the 6 aggregates"))
    validate = with_target(sub.add_parser("validate", help="counts, keys, FKs, business checks, row fingerprints"))
    validate.add_argument("--json-out", type=Path)
    reset = with_target(sub.add_parser("reset", help="drop and rebuild a target's datasets"))
    reset.add_argument("--confirm", action="append", default=[], metavar="DATASET")
    with_load_options(reset)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    specs = build_specs()
    if args.command == "stage":
        return cmd_stage(args.data_dir, specs)
    config = load_config(args.config)
    bq = BigQuery(config["project_id"], config["bigquery_location"], verbose=args.verbose)
    try:
        if args.command == "datasets":
            return cmd_datasets(bq, config, list(TARGETS) if args.target == "all" else [args.target])
        if args.command == "load":
            return cmd_load(bq, config, specs, args.data_dir, args.target, replace=args.replace,
                            partition=args.partition, correlation_id=args.correlation_id,
                            concurrency=args.concurrency, skip_stage=args.skip_stage)
        if args.command == "views":
            return cmd_views(bq, config, args.target)
        if args.command == "aggregates":
            return cmd_aggregates(bq, config, args.target)
        if args.command == "validate":
            return cmd_validate(bq, config, specs, args.data_dir, args.target, args.json_out)
        if args.command == "reset":
            return cmd_reset(bq, config, specs, args.data_dir, args.target, args.confirm,
                             args.correlation_id, args.concurrency, args.partition)
    except BqError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    raise AssertionError(args.command)


if __name__ == "__main__":
    sys.exit(main())
