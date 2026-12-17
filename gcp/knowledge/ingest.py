"""Build and (after billing exists) import the hotel knowledge corpus into Agent Search.

Dry run (no cloud calls): parses foundryiq-docs/, writes HTML content files, the JSON Lines
import manifest, and the field schema under gcp/knowledge/build/.

    gcp/.venv/bin/python gcp/knowledge/ingest.py --dry-run --bucket YOUR_BUCKET

Live import (requires billing, an existing data store, and a GCS bucket):

    gcp/.venv/bin/python gcp/knowledge/ingest.py --bucket YOUR_BUCKET --data-store hotel-knowledge
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from hotel_knowledge.documents import import_record, load_corpus  # noqa: E402

REPO_ROOT = HERE.parent.parent
DEFAULT_CORPUS = REPO_ROOT / "foundryiq-docs"
DEFAULT_BUILD = HERE / "build"
CONFIG_PATH = HERE.parent / "config.json"

# Fields the search wrapper filters on must be indexable; all metadata is retrievable for citations.
SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "document_id": {"type": "string", "retrievable": True, "indexable": True},
        "title": {"type": "string", "retrievable": True, "searchable": True},
        "property_id": {"type": "string", "retrievable": True, "indexable": True},
        "doc_type": {"type": "string", "retrievable": True, "indexable": True},
        "valid_from": {"type": "string", "retrievable": True},
        "valid_to": {"type": "string", "retrievable": True},
        "valid_from_key": {"type": "integer", "retrievable": True, "indexable": True},
        "valid_to_key": {"type": "integer", "retrievable": True, "indexable": True},
        "locale": {"type": "string", "retrievable": True, "indexable": True},
        "source_path": {"type": "string", "retrievable": True},
    },
}


def build(corpus: Path, out: Path, bucket: str, prefix: str) -> dict[str, object]:
    documents = load_corpus(corpus)
    html_dir = out / "html"
    html_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    for document in documents:
        (html_dir / f"{document.document_id}.html").write_text(document.html(), encoding="utf-8")
        uri = f"gs://{bucket}/{prefix.strip('/')}/html/{document.document_id}.html"
        lines.append(json.dumps(import_record(document, uri), ensure_ascii=False, sort_keys=True))
    (out / "documents.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "schema.json").write_text(json.dumps(SCHEMA, indent=2) + "\n", encoding="utf-8")
    return {
        "documents": len(documents),
        "by_doc_type": dict(Counter(d.category for d in documents)),
        "chain_wide": sum(d.property_id == "chain-wide" for d in documents),
        "properties": len({d.property_id for d in documents} - {"chain-wide"}),
        "dated": sum(d.valid_to.year < 2099 for d in documents),
        "jsonl": str(out / "documents.jsonl"),
    }


def upload_and_import(out: Path, bucket: str, prefix: str, project: str, location: str, data_store: str) -> str:
    from google.cloud import discoveryengine_v1 as discoveryengine
    from google.cloud import storage

    blob_root = prefix.strip("/")
    target = storage.Client(project=project).bucket(bucket)
    for path in sorted((out / "html").glob("*.html")):
        target.blob(f"{blob_root}/html/{path.name}").upload_from_filename(path, content_type="text/html")
    target.blob(f"{blob_root}/documents.jsonl").upload_from_filename(
        out / "documents.jsonl", content_type="application/json"
    )
    options = None if location == "global" else {"api_endpoint": f"{location}-discoveryengine.googleapis.com"}
    client = discoveryengine.DocumentServiceClient(client_options=options)
    parent = client.branch_path(project=project, location=location, data_store=data_store, branch="default_branch")
    operation = client.import_documents(
        request=discoveryengine.ImportDocumentsRequest(
            parent=parent,
            gcs_source=discoveryengine.GcsSource(
                input_uris=[f"gs://{bucket}/{blob_root}/documents.jsonl"], data_schema="document"
            ),
            reconciliation_mode=discoveryengine.ImportDocumentsRequest.ReconciliationMode.FULL,
        )
    )
    return operation.operation.name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--out", type=Path, default=DEFAULT_BUILD)
    parser.add_argument("--bucket", required=True, help="GCS bucket holding content + manifest")
    parser.add_argument("--prefix", default="hotel-knowledge")
    parser.add_argument("--project", default=None, help="Defaults to gcp/config.json project_id")
    parser.add_argument("--location", default="global", help="Agent Search location: global, us, or eu")
    parser.add_argument("--data-store", default="hotel-knowledge")
    args = parser.parse_args(argv)

    summary = build(args.corpus, args.out, args.bucket, args.prefix)
    print(json.dumps(summary, indent=2))
    if args.dry_run:
        print("Dry run: no upload or import performed.")
        return 0
    project = args.project or json.loads(CONFIG_PATH.read_text())["project_id"]
    print("Import operation:", upload_and_import(args.out, args.bucket, args.prefix, project, args.location, args.data_store))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
