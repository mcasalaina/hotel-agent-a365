"""Build Databricks source notebooks from the checked-in Fabric contracts."""

import argparse
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS = {
    "DATE_START",
    "DATE_END",
    "SOURCE_TABLE_SPECS",
    "PROPERTY_CURRENCY_TABLES",
    "assert_no_duplicates",
    "assert_row_count",
    "assert_foreign_key",
    "assert_date_window",
    "assert_property_currency",
    "add_mutation_metadata",
}


def code_cells(name: str) -> list[str]:
    path = ROOT / "fabric/notebooks" / f"{name}.ipynb"
    notebook = json.loads(path.read_text(encoding="utf-8"))
    return [
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    ]


def build_initial_load() -> str:
    sections = code_cells("initial_load")
    contract, = (text for text in sections if "SOURCE_TABLE_SPECS: " in text)
    seed, = (text for text in sections if "operations_tables = {" in text)
    definitions = {}
    for node in ast.parse(contract).body:
        if isinstance(node, ast.FunctionDef):
            name = node.name
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
        else:
            continue
        if name in DEFINITIONS:
            definitions[name] = ast.get_source_segment(contract, node)
    if definitions.keys() != DEFINITIONS:
        raise ValueError(f"Missing seed definitions: {sorted(DEFINITIONS - definitions.keys())}")

    checks_start = seed.index('print("Validating cross-table business rules")')
    writes_start = seed.index('print("Writing authoritative Delta tables")')
    fixtures_start = seed.index('fixture_scenarios = fixture_manifest["scenarios"]')
    result_start = seed.index("result = {", fixtures_start)
    return render("initial_load", (
        ("# Shared table definitions", "\n\n".join(definitions.values())),
        ("# Shared business checks and table transforms", seed[checks_start:writes_start].strip()),
        ("# Shared fixture checks", seed[fixtures_start:result_start].strip()),
    ))


def build_aggregate_refresh() -> str:
    logic, = (text for text in code_cells("aggregate_refresh") if "operations_metrics = read_delta(" in text)
    start = logic.index("operations_metrics = read_delta(")
    targets = logic.index("for table_name, dataframe in {", start)
    target_dict, = (
        node.iter.func.value
        for node in ast.parse(logic).body
        if isinstance(node, ast.For)
        and isinstance(node.iter, ast.Call)
        and isinstance(node.iter.func, ast.Attribute)
        and isinstance(node.iter.func.value, ast.Dict)
    )
    body = logic[start:targets].replace(
        "read_delta(workspace_id, hotel_guest_services_lakehouse_id, ", "read_delta("
    )
    body += "aggregate_targets = " + ast.get_source_segment(logic, target_dict)
    return render("aggregate_refresh", (("# Shared aggregate logic", body),))


PORTS = {
    "deterministic_reset": "HotelAuthoritativeReset",
    "validation": "HotelValidation",
    "reservation_action": "HotelReservationAction",
    "restaurant_action": "HotelRestaurantAction",
    "billing_dispute_action": "HotelBillingDisputeAction",
    "service_request_action": "HotelServiceRequestAction",
}
SCHEMA_DEFAULTS = {
    "hotel_operations_lakehouse_id": "hotel_operations",
    "hotel_guest_services_lakehouse_id": "hotel_guest_services",
}
SHIM = '''# Fabric notebookutils compatibility for Databricks serverless.
import re as _re


class _Fs:
    def head(self, path, max_bytes=65536):
        if path.startswith("/Volumes/"):
            with open(path, encoding="utf-8") as stream:
                return stream.read(max_bytes)
        return dbutils.fs.head(path, max_bytes)

    def exists(self, path):
        if _re.fullmatch(r"[a-z0-9_]+\\.[a-z0-9_]+\\.[a-z0-9_]+", path):
            return spark.catalog.tableExists(path)
        try:
            dbutils.fs.ls(path)
            return True
        except Exception:
            return False

    def rm(self, path, recurse=False):
        if _re.fullmatch(r"[a-z0-9_]+\\.[a-z0-9_]+\\.[a-z0-9_]+", path):
            spark.sql(f"DROP TABLE IF EXISTS {path}")
        else:
            dbutils.fs.rm(path, recurse)


class _Notebook:
    def exit(self, value):
        dbutils.notebook.exit(value)

    def run(self, name, timeout, arguments, workspace=None):
        if name != "HotelInitialLoad":
            raise ValueError(f"Unsupported nested notebook: {name}")
        return dbutils.notebook.run("./HotelInitialLoad", timeout, {
            "catalog": arguments["workspace_id"],
            "correlation_id": arguments["correlation_id"],
            "operations_schema": arguments["hotel_operations_lakehouse_id"],
            "guest_services_schema": arguments["hotel_guest_services_lakehouse_id"],
        })


class _NotebookUtils:
    fs = _Fs()
    notebook = _Notebook()


notebookutils = _NotebookUtils()

# Spark Connect cannot infer a type for an all-None column; Fabric Spark can. Omit such keys so
# Delta appends and merges treat them as null, which matches the Fabric result.
_create_data_frame = spark.createDataFrame


def _create_data_frame_without_null_columns(data, schema=None, *args, **kwargs):
    if schema is None and isinstance(data, list) and data and all(isinstance(row, dict) for row in data):
        keys = [key for key in data[0] if any(row.get(key) is not None for row in data)]
        data = [{key: row.get(key) for key in keys} for row in data]
    return _create_data_frame(data, schema, *args, **kwargs)


spark.createDataFrame = _create_data_frame_without_null_columns
'''
REWRITES = (
    ('return f"abfss://{workspace_id}@onelake.dfs.fabric.microsoft.com/{lakehouse_id}/Tables/{table_name}"',
     'return f"{workspace_id}.{lakehouse_id}.{table_name}"'),
    (".save(table_path(", ".saveAsTable(table_path("),
    ('spark.read.format("delta").load(table_path(', "spark.table(table_path("),
    ('spark.read.format("delta").load(path)', "spark.table(path)"),
    ("DeltaTable.forPath(spark, table_path(", "DeltaTable.forName(spark, table_path("),
    ("import notebookutils\n", ""),
)


def build_port(name: str) -> str:
    """Port a Fabric notebook: OneLake paths become catalog.schema.table names and parameters become widgets.

    workspace_id is the Unity Catalog catalog; each lakehouse ID is a schema in that catalog.
    """
    cells = code_cells(name)
    widgets = []
    for node in ast.parse(cells[0]).body:
        if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)):
            raise ValueError(f"Unsupported parameter in {name}: {ast.get_source_segment(cells[0], node)}")
        key, default = node.targets[0].id, node.value.value
        text = SCHEMA_DEFAULTS.get(key, "" if key == "workspace_id" else default)
        if key == "source_root":
            text = ""
        cast = {bool: f'dbutils.widgets.get("{key}").lower() == "true"', int: f'int(dbutils.widgets.get("{key}"))'}.get(
            type(default), f'dbutils.widgets.get("{key}")')
        widgets.append(f"dbutils.widgets.text({key!r}, {str(text)!r})\n{key} = {cast}")
    widgets.append(
        'if not _re.fullmatch(r"[a-z][a-z0-9_]*", workspace_id):\n'
        '    raise ValueError("Set workspace_id to the Unity Catalog catalog.")\n'
        'for _schema in (globals().get("hotel_operations_lakehouse_id"), globals().get("hotel_guest_services_lakehouse_id")):\n'
        '    if _schema is not None and not _re.fullmatch(r"[a-z][a-z0-9_]*", _schema):\n'
        '        raise ValueError("Lakehouse IDs must be schema names in the catalog.")'
    )
    if "source_root" in cells[0]:
        widgets.append('source_root = source_root or f"/Volumes/{workspace_id}/hotel_operations/staging/hotel-data"')
    if name == "deterministic_reset":
        widgets.append(
            'dbutils.widgets.text("confirm_catalog", "")\n'
            'if dbutils.widgets.get("confirm_catalog") != workspace_id:\n'
            '    raise ValueError("Destructive reset: set confirm_catalog to the target catalog name.")'
        )
    body = "\n\n".join(cells[1:])
    for old, new in REWRITES:
        body = body.replace(old, new)
    for leftover in ("onelake.dfs.fabric", "forPath", ".load(table_path", ".save(table_path"):
        if leftover in body.replace('source_root.startswith("abfss://")', ""):
            if leftover != "onelake.dfs.fabric" or "/Files/" not in body:
                raise ValueError(f"Unconverted Fabric reference in {name}: {leftover}")
    code = "\n\n# COMMAND ----------\n\n".join((SHIM, "\n".join(widgets), body))
    future = "from __future__ import annotations\n"
    code = "# Databricks notebook source\n" + future + code.replace(future, "")
    compile(code, f"<{name}>", "exec")
    return code


def render(name: str, replacements: tuple[tuple[str, str], ...]) -> str:
    template = (ROOT / "databricks" / f"{name}.py").read_text(encoding="utf-8")
    for marker, body in replacements:
        if template.count(marker) != 1:
            raise ValueError(f"Expected one template marker: {marker}")
        template = template.replace(marker, body)
    compile(template, f"<{name}>", "exec")
    return template


if __name__ == "__main__":
    builders = {"initial_load": build_initial_load, "aggregate_refresh": build_aggregate_refresh,
                **{port: (lambda port=port: build_port(port)) for port in PORTS}}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notebook", choices=builders)
    print(builders[parser.parse_args().notebook](), end="")
