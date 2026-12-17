#!/usr/bin/env python3
"""Validate the Data Studio report spec and render a Linking API URL from config.

  python gcp/report/report.py validate   check the spec against measures.json and the views
  python gcp/report/report.py link       print a Linking API URL that opens a blank report
                                         with one BigQuery data source per semantic view

Data Studio has no general report-creation API. The Linking API URL only creates the
data sources; the 19 visuals are built by hand from report_spec.json (see README.md).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "semantic"))
import semantic  # noqa: E402

SPEC_FILE = HERE / "report_spec.json"
LINKING_BASE = "https://datastudio.google.com/reporting/create"
VISUAL_TYPES = {"scorecard", "time_series", "column_chart", "table"}


def load_spec(path: Path = SPEC_FILE) -> dict[str, Any]:
    return json.loads(path.read_text())


def view_columns(view: str) -> set[str]:
    """Output column names of a semantic view template (final SELECT list)."""
    files = list(semantic.VIEWS_DIR.glob(f"*_{view}.sql"))
    if len(files) != 1:
        raise KeyError(view)
    text = files[0].read_text()
    select = text[text.rindex("\nSELECT") : text.rindex("\nFROM")]
    cols = set()
    for line in select.splitlines()[1:]:
        line = line.strip().rstrip(",")
        if line:
            cols.add(re.split(r"\s+AS\s+|\.", line)[-1].strip())
    return cols


def validate(spec: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    measures = {m["id"] for m in semantic.load_measures()}
    sources = spec["data_sources"]
    calc = spec["calculated_fields"]
    for page in spec["pages"]:
        for v in page["visuals"]:
            where = f"{page['id']}/{v['id']}"
            if v["type"] not in VISUAL_TYPES:
                errors.append(f"{where}: unknown type {v['type']}")
            src = sources.get(v["data_source"])
            if src is None:
                errors.append(f"{where}: unknown data source {v['data_source']}")
                continue
            if "view" in src:
                fields = view_columns(src["view"]) | set(calc.get(v["data_source"], {}))
                for name in [v.get("dimension")] + [m["field"] for m in v["metrics"]]:
                    if name and name not in fields:
                        errors.append(f"{where}: field {name} not in {src['view']}")
            for m in v["metrics"]:
                if m["measure"] is not None and m["measure"] not in measures:
                    errors.append(f"{where}: unknown measure {m['measure']}")
                if m["field"] not in calc.get(v["data_source"], {}) and "aggregation" not in m:
                    errors.append(f"{where}: raw field {m['field']} needs an aggregation")
    return errors


def linking_url(spec: dict[str, Any], cfg: dict[str, Any]) -> str:
    values = semantic.template_values(cfg)
    params: list[tuple[str, str]] = [("r.reportName", spec["report_name"]), ("c.mode", "edit")]
    for alias, src in spec["data_sources"].items():
        p = f"ds.{alias}."
        params += [(p + "connector", "bigQuery"), (p + "datasourceName", f"hotel {alias}"),
                   (p + "projectId", cfg["project_id"])]
        if "view" in src:
            params += [(p + "type", "TABLE"), (p + "datasetId", values["sem"]),
                       (p + "tableId", src["view"])]
        else:
            params += [(p + "type", "CUSTOM_QUERY"),
                       (p + "sql", semantic.render(src["custom_query"], values))]
    return LINKING_BASE + "?" + urlencode(params)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("validate", "link"))
    parser.add_argument("--config", type=Path, default=semantic.DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    spec = load_spec()
    if args.command == "validate":
        errors = validate(spec)
        print("\n".join(errors) if errors else "report spec ok: "
              + ", ".join(f"{p['id']}={len(p['visuals'])}" for p in spec["pages"]))
        return 1 if errors else 0
    print(linking_url(spec, semantic.load_config(args.config)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
