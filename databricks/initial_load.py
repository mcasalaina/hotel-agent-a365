# Databricks notebook source
import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from pyspark.sql import DataFrame, functions as F, types as T

# Shared table definitions

dbutils.widgets.text("catalog", "hotel")
dbutils.widgets.text("correlation_id", "")
dbutils.widgets.text("operations_schema", "hotel_operations")
dbutils.widgets.text("guest_services_schema", "hotel_guest_services")
catalog = dbutils.widgets.get("catalog")
operations_schema = dbutils.widgets.get("operations_schema")
guest_services_schema = dbutils.widgets.get("guest_services_schema")
correlation_id = str(UUID(dbutils.widgets.get("correlation_id")))
if not all(re.fullmatch(r"[a-z][a-z0-9_]*", name) for name in (catalog, operations_schema, guest_services_schema)):
    raise ValueError("Invalid Unity Catalog identifier.")
source_root = Path(f"/Volumes/{catalog}/hotel_operations/staging/hotel-data")
manifest = json.loads((source_root / "manifest.json").read_text(encoding="utf-8"))
fixture_manifest = json.loads((source_root / "business_scenarios.json").read_text(encoding="utf-8"))
descriptions = json.loads((source_root / "schema-descriptions.json").read_text(encoding="utf-8"))
if any(set(manifest[field]) != set(SOURCE_TABLE_SPECS) for field in ("counts", "hashes")):
    raise ValueError("The staging manifest does not match the authoritative source table contract.")

loaded: dict[str, DataFrame] = {}
for table_name, spec in SOURCE_TABLE_SPECS.items():
    path = source_root / f"{table_name}.csv"
    with path.open("rb") as stream:
        actual_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual_hash != manifest["hashes"][table_name]:
        raise ValueError(f"Manifest hash mismatch for {path.name}")
    loaded[table_name] = (
        spark.read.option("header", True)
        .option("enforceSchema", False)
        .option("mode", "FAILFAST")
        .schema(spec["schema"])
        .csv(str(path))
    )
    assert_no_duplicates(loaded[table_name], list(spec["primary_key"]), table_name)
    assert_row_count(loaded[table_name], int(manifest["counts"][table_name]), table_name)

# Shared business checks and table transforms

# Shared fixture checks

targets = {
    **{f"{catalog}.{operations_schema}.{name}": frame for name, frame in operations_tables.items()},
    **{f"{catalog}.{guest_services_schema}.{name}": frame for name, frame in guest_service_tables.items()},
}
existing = [name for name in targets if spark.catalog.tableExists(name)]
if existing:
    raise ValueError(f"Initial load cannot overwrite existing tables: {', '.join(existing)}")

counts = {}
for name, frame in targets.items():
    for column in frame.columns:
        if column in descriptions["columns"]:
            frame = frame.withMetadata(column, {"comment": descriptions["columns"][column]})
    frame.write.format("delta").mode("overwrite").saveAsTable(name)
    counts[name] = spark.table(name).count()
    table_name = name.rsplit(".", 1)[-1]
    description = descriptions["tables"][table_name].replace("\\", "\\\\").replace("'", "\\'")
    spark.sql(f"COMMENT ON TABLE {name} IS '{description}'")

dbutils.notebook.exit(json.dumps({"correlation_id": correlation_id, "counts": counts}))
