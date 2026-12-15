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


def render(name: str, replacements: tuple[tuple[str, str], ...]) -> str:
    template = (ROOT / "databricks" / f"{name}.py").read_text(encoding="utf-8")
    for marker, body in replacements:
        if template.count(marker) != 1:
            raise ValueError(f"Expected one template marker: {marker}")
        template = template.replace(marker, body)
    compile(template, f"<{name}>", "exec")
    return template


if __name__ == "__main__":
    builders = {"initial_load": build_initial_load, "aggregate_refresh": build_aggregate_refresh}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notebook", choices=builders)
    print(builders[parser.parse_args().notebook](), end="")
