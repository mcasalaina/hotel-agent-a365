"""Offline tests for gcp/knowledge: import JSONL metadata and filter-enforcing search."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gcp" / "knowledge"))

from hotel_knowledge.search import KnowledgeSearch, SearchHit, build_filter  # noqa: E402


def _load_ingest():
    spec = importlib.util.spec_from_file_location("gcp_knowledge_ingest", ROOT / "gcp" / "knowledge" / "ingest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _hit(doc_id: str, property_id: str, valid_from: str = "2026-01-01", valid_to: str = "2099-12-31") -> SearchHit:
    return SearchHit(
        id=doc_id,
        struct_data={"property_id": property_id, "valid_from": valid_from, "valid_to": valid_to, "title": doc_id},
        snippets=(f"snippet {doc_id}",),
    )


class RecordingTransport:
    def __init__(self, hits: list[SearchHit] | None = None) -> None:
        self.calls: list[tuple[str, str, int]] = []
        self.hits = hits or []

    def __call__(self, query: str, expression: str, page_size: int) -> list[SearchHit]:
        self.calls.append((query, expression, page_size))
        return list(self.hits)


def test_dry_run_builds_jsonl_with_metadata_for_every_document(tmp_path: Path) -> None:
    ingest = _load_ingest()
    out = tmp_path / "build"
    assert ingest.main(["--dry-run", "--bucket", "test-bucket", "--out", str(out)]) == 0
    rows = [json.loads(line) for line in (out / "documents.jsonl").read_text().splitlines()]
    corpus = sorted((ROOT / "foundryiq-docs").rglob("*.generated.md"))
    assert len(rows) == len(corpus) == 95
    assert len({row["id"] for row in rows}) == 95
    for row in rows:
        data = row["structData"]
        assert data["property_id"] == "chain-wide" or data["property_id"].startswith("HTL-")
        assert data["valid_from_key"] == int(data["valid_from"].replace("-", ""))
        assert data["valid_to_key"] == int(data["valid_to"].replace("-", ""))
        assert data["doc_type"]
        assert row["content"]["uri"] == f"gs://test-bucket/hotel-knowledge/html/{row['id']}.html"
        assert (out / "html" / f"{row['id']}.html").is_file()
    assert sum(row["structData"]["property_id"] == "chain-wide" for row in rows) == 15


def test_filter_always_has_validity_window_and_property_scope() -> None:
    assert build_filter(None, date(2026, 11, 8)) == "valid_from_key <= 20261108 AND valid_to_key >= 20261108"
    assert build_filter("HTL-004", date(2026, 11, 8)) == (
        'valid_from_key <= 20261108 AND valid_to_key >= 20261108 AND property_id: ANY("HTL-004", "chain-wide")'
    )
    with pytest.raises(ValueError):
        build_filter('HTL-004") OR property_id: ANY("HTL-009', date(2026, 11, 8))


def test_search_applies_filter_and_drops_out_of_scope_hits() -> None:
    transport = RecordingTransport([
        _hit("ok", "HTL-001"),
        _hit("shared", "chain-wide"),
        _hit("other-hotel", "HTL-009"),
        _hit("expired", "HTL-001", valid_to="2026-10-01"),
    ])
    search = KnowledgeSearch(transport, today=lambda: date(2026, 11, 8))
    result = search.search("What time is breakfast at Hotel Seattle Waterfront?")
    _, expression, _ = transport.calls[0]
    assert 'property_id: ANY("HTL-001", "chain-wide")' in expression
    assert "valid_from_key <= 20261108" in expression
    assert [r["id"] for r in result["references"]] == ["ok", "shared"]
    assert result["out_of_scope_results_dropped"] == 2
    assert result["property"]["official_name"] == "Hotel Seattle Waterfront"


def test_search_without_property_still_enforces_date_window() -> None:
    transport = RecordingTransport([_hit("future", "chain-wide", valid_from="2027-01-01")])
    search = KnowledgeSearch(transport, today=lambda: date(2026, 11, 8))
    result = search.search("What is the pet policy?")
    assert "valid_to_key >= 20261108" in transport.calls[0][1]
    assert result["references"] == []


def test_named_hotel_conflicting_with_confirmed_property_is_rejected() -> None:
    search = KnowledgeSearch(RecordingTransport(), today=lambda: date(2026, 11, 8))
    with pytest.raises(ValueError):
        search.search(
            "Parking at Hotel London Mayfair for my reservation property. Confirmed from hotel data: HTL-001",
            "HTL-001",
        )


def test_reservation_property_lookup_requires_confirmation_marker() -> None:
    transport = RecordingTransport()
    search = KnowledgeSearch(transport, today=lambda: date(2026, 11, 8))
    with pytest.raises(ValueError, match="Cross-source"):
        search.search("What is the parking policy at my reservation's property?", "HTL-002")
    assert transport.calls == []
