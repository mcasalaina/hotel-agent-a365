# Databricks notebook source
import json
import re
from uuid import UUID

from pyspark.sql import DataFrame, functions as F

dbutils.widgets.text("catalog", "hotel")
dbutils.widgets.text("correlation_id", "")
catalog = dbutils.widgets.get("catalog")
correlation_id = str(UUID(dbutils.widgets.get("correlation_id")))
if not re.fullmatch(r"[a-z][a-z0-9_]*", catalog):
    raise ValueError("Invalid Unity Catalog identifier.")


def read_delta(table_name: str) -> DataFrame:
    if table_name.startswith("ops_"):
        return spark.table(f"{catalog}.hotel_operations.{table_name.removeprefix('ops_')}")
    return spark.table(f"{catalog}.hotel_guest_services.{table_name}")


# Shared aggregate logic

counts = {}
for name, frame in aggregate_targets.items():
    target = f"{catalog}.hotel_guest_services.{name}"
    frame.write.format("delta").mode("overwrite").option("overwriteSchema", True).saveAsTable(target)
    counts[name] = spark.table(target).count()

dbutils.notebook.exit(json.dumps({"correlation_id": correlation_id, "counts": counts}))
