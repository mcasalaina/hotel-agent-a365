"""Parse the foundryiq-docs corpus into Agent Search (Vertex AI Search) import records."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from hotel_knowledge.catalog import SHARED_PROPERTY_ID, is_property_id

REQUIRED_FIELDS = (
    "document_id",
    "title",
    "property_id",
    "category",
    "valid_from",
    "valid_to",
    "locale",
    "source_path",
)
DOCUMENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)


@dataclass(frozen=True)
class KnowledgeDocument:
    document_id: str
    title: str
    property_id: str
    category: str
    valid_from: date
    valid_to: date
    locale: str
    source_path: str
    body: str

    def struct_data(self) -> dict[str, object]:
        return {
            "document_id": self.document_id,
            "title": self.title,
            "property_id": self.property_id,
            "doc_type": self.category,
            "valid_from": self.valid_from.isoformat(),
            "valid_to": self.valid_to.isoformat(),
            "valid_from_key": date_key(self.valid_from),
            "valid_to_key": date_key(self.valid_to),
            "locale": self.locale,
            "source_path": self.source_path,
        }

    def html(self) -> str:
        paragraphs = []
        for block in re.split(r"\n\s*\n", self.body.strip()):
            text = " ".join(line.strip() for line in block.splitlines())
            if text.startswith("#"):
                level = min(len(text) - len(text.lstrip("#")), 6)
                paragraphs.append(f"<h{level}>{html.escape(text.lstrip('#').strip())}</h{level}>")
            elif text:
                paragraphs.append(f"<p>{html.escape(text)}</p>")
        return (
            f'<!DOCTYPE html><html lang="{html.escape(self.locale)}"><head><meta charset="utf-8">'
            f"<title>{html.escape(self.title)}</title></head><body>"
            + "".join(paragraphs)
            + "</body></html>\n"
        )


def date_key(value: date) -> int:
    """Integer YYYYMMDD key used for numeric validity-window filters."""
    return value.year * 10000 + value.month * 100 + value.day


def parse_document(path: Path) -> KnowledgeDocument:
    match = FRONTMATTER.match(path.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"{path}: missing YAML frontmatter")
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError(f"{path}: malformed frontmatter line {line!r}")
        fields[key.strip()] = value.strip()
    missing = [name for name in REQUIRED_FIELDS if not fields.get(name)]
    if missing:
        raise ValueError(f"{path}: missing frontmatter fields {missing}")
    if not DOCUMENT_ID_PATTERN.match(fields["document_id"]):
        raise ValueError(f"{path}: document_id is not a valid Agent Search document ID")
    property_id = fields["property_id"]
    if property_id != SHARED_PROPERTY_ID and not is_property_id(property_id):
        raise ValueError(f"{path}: invalid property_id {property_id!r}")
    valid_from = date.fromisoformat(fields["valid_from"])
    valid_to = date.fromisoformat(fields["valid_to"])
    if valid_to < valid_from:
        raise ValueError(f"{path}: valid_to precedes valid_from")
    return KnowledgeDocument(
        document_id=fields["document_id"],
        title=fields["title"],
        property_id=property_id,
        category=fields["category"],
        valid_from=valid_from,
        valid_to=valid_to,
        locale=fields["locale"],
        source_path=fields["source_path"],
        body=match.group(2),
    )


def load_corpus(root: Path) -> list[KnowledgeDocument]:
    documents = [parse_document(path) for path in sorted(root.rglob("*.generated.md"))]
    seen: set[str] = set()
    for document in documents:
        if document.document_id in seen:
            raise ValueError(f"duplicate document_id {document.document_id}")
        seen.add(document.document_id)
    return documents


def import_record(document: KnowledgeDocument, content_uri: str) -> dict[str, object]:
    """One JSON Lines row in the documented `structData` + `content.uri` import format."""
    return {
        "id": document.document_id,
        "structData": document.struct_data(),
        "content": {"mimeType": "text/html", "uri": content_uri},
    }
