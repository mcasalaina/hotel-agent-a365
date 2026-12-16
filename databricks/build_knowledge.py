"""Load the approved hotel knowledge documents into a Vector Search index (the Foundry IQ analog)."""

import argparse
import re
import time
from pathlib import Path

from workspace import ROOT, Workspace

ENDPOINT = "hotel-knowledge"
TABLE = "hotel_guest_services.hotel_knowledge"
EMBEDDING_MODEL = "databricks-gte-large-en"
FIELDS = ("document_id", "title", "property_id", "category", "valid_from", "valid_to", "locale", "source_path")


def documents(root: Path = ROOT / "foundryiq-docs") -> list[dict[str, str]]:
    rows = []
    for path in sorted(root.glob("*/*.generated.md")):
        text = path.read_text(encoding="utf-8")
        match = re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, flags=re.DOTALL)
        if not match:
            raise ValueError(f"Missing front matter: {path}")
        meta = dict(line.split(": ", 1) for line in match.group(1).splitlines())
        if set(FIELDS) - set(meta):
            raise ValueError(f"Incomplete front matter: {path}")
        rows.append({**{key: meta[key] for key in FIELDS}, "content": f"{meta['title']}\n\n{match.group(2).strip()}"})
    if len({row["document_id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate document IDs.")
    return rows


def literal(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def load_table(w: Workspace, warehouse: str, catalog: str, rows: list[dict[str, str]]) -> None:
    w.sql(warehouse, catalog, f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        document_id STRING NOT NULL COMMENT 'Stable document key from the front matter.',
        title STRING, property_id STRING COMMENT 'HTL-### or chain-wide.',
        category STRING, valid_from DATE, valid_to DATE,
        valid_from_key INT COMMENT 'valid_from as yyyymmdd, for Vector Search range filters.',
        valid_to_key INT COMMENT 'valid_to as yyyymmdd, for Vector Search range filters.',
        locale STRING, source_path STRING, content STRING,
        CONSTRAINT hotel_knowledge_pk PRIMARY KEY (document_id))
        COMMENT 'Approved hotel property, policy, dining and operations knowledge. Analog of the Foundry IQ knowledge sources.'
        TBLPROPERTIES (delta.enableChangeDataFeed = true)""")
    values = ",\n".join(
        "(" + ", ".join([
            literal(row["document_id"]), literal(row["title"]), literal(row["property_id"]),
            literal(row["category"]), f"DATE {literal(row['valid_from'])}", f"DATE {literal(row['valid_to'])}",
            row["valid_from"].replace("-", ""), row["valid_to"].replace("-", ""),
            literal(row["locale"]), literal(row["source_path"]), literal(row["content"]),
        ]) + ")"
        for row in rows
    )
    w.sql(warehouse, catalog, f"""MERGE INTO {TABLE} t USING (SELECT * FROM VALUES {values}
        AS s(document_id, title, property_id, category, valid_from, valid_to, valid_from_key, valid_to_key,
             locale, source_path, content)) s
        ON t.document_id = s.document_id
        WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *
        WHEN NOT MATCHED BY SOURCE THEN DELETE""")


def wait(check, what: str, timeout: int = 3600) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise TimeoutError(f"{what} not ready.")
        time.sleep(20)


def ensure_index(w: Workspace, catalog: str) -> str:
    endpoints = {item["name"] for item in w.request("GET", "/api/2.0/vector-search/endpoints").get("endpoints", [])}
    if ENDPOINT not in endpoints:
        w.request("POST", "/api/2.0/vector-search/endpoints", {"name": ENDPOINT, "endpoint_type": "STANDARD"})
    wait(lambda: w.request("GET", f"/api/2.0/vector-search/endpoints/{ENDPOINT}")
         ["endpoint_status"]["state"] == "ONLINE", "Vector Search endpoint")
    index = f"{catalog}.{TABLE}_index"
    try:
        w.request("GET", f"/api/2.0/vector-search/indexes/{index}")
        w.request("POST", f"/api/2.0/vector-search/indexes/{index}/sync")
    except Exception as error:
        if "404" not in str(error) and "does not exist" not in str(error).lower():
            raise
        w.request("POST", "/api/2.0/vector-search/indexes", {
            "name": index,
            "endpoint_name": ENDPOINT,
            "primary_key": "document_id",
            "index_type": "DELTA_SYNC",
            "delta_sync_index_spec": {
                "source_table": f"{catalog}.{TABLE}",
                "pipeline_type": "TRIGGERED",
                "embedding_source_columns": [{"name": "content", "embedding_model_endpoint_name": EMBEDDING_MODEL}],
                "columns_to_sync": ["document_id", "content", *FIELDS[1:], "valid_from_key", "valid_to_key"],
            },
        })
    wait(lambda: w.request("GET", f"/api/2.0/vector-search/indexes/{index}")["status"].get("ready"), "Index")
    return index


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("subscription")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--warehouse", required=True)
    args = parser.parse_args()
    w = Workspace(args.host, args.subscription)
    rows = documents()
    load_table(w, args.warehouse, args.catalog, rows)
    print(len(rows), "documents loaded")
    print(ensure_index(w, args.catalog))


if __name__ == "__main__":
    main()
