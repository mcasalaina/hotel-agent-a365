"""Filter-enforcing Agent Search (Vertex AI Search) wrapper used by `search_hotel_knowledge`.

The property and validity-window filters are built here and always sent server-side. The
model never supplies a filter string. Results are re-checked client-side so a misconfigured
data store schema can never leak another property's or an expired document into an answer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from hotel_knowledge.catalog import (
    PROPERTY_NAMES,
    SHARED_PROPERTY_ID,
    is_property_id,
    named_property_ids,
    official_property_name,
)
from hotel_knowledge.documents import date_key

DEFAULT_CONFIRMATION_SOURCE = "hotel data"


@dataclass(frozen=True)
class SearchHit:
    id: str
    struct_data: Mapping[str, Any]
    snippets: tuple[str, ...] = ()


SearchTransport = Callable[[str, str, int], list[SearchHit]]
"""(query, filter_expression, page_size) -> hits. Injected for tests and live clients."""


def build_filter(property_id: str | None, as_of: date) -> str:
    """Agent Search filter: numeric validity window plus property-or-chain-wide scope.

    Syntax follows https://docs.cloud.google.com/generative-ai-app-builder/docs/filter-search-metadata
    (`numerical_field comparison double` and `text_field: ANY("literal", ...)`).
    """
    key = date_key(as_of)
    date_clause = f"valid_from_key <= {key} AND valid_to_key >= {key}"
    if not property_id:
        return date_clause
    if not is_property_id(property_id):
        raise ValueError(f"Unknown property_id {property_id!r}.")
    return f'{date_clause} AND property_id: ANY("{property_id}", "{SHARED_PROPERTY_ID}")'


def confirmation_pattern(source: str) -> re.Pattern[str]:
    return re.compile(
        rf"\bconfirmed\s+from\s+{re.escape(source)}\s*:\s*(HTL-\d{{3}})\b", re.IGNORECASE
    )


class KnowledgeSearch:
    """Citation-backed hotel knowledge retrieval with mandatory server-side filters."""

    def __init__(
        self,
        transport: SearchTransport,
        *,
        page_size: int = 6,
        confirmation_source: str = DEFAULT_CONFIRMATION_SOURCE,
        today: Callable[[], date] | None = None,
    ) -> None:
        self._transport = transport
        self._page_size = page_size
        self._confirmation = confirmation_pattern(confirmation_source)
        self._confirmation_source = confirmation_source
        self._today = today or (lambda: datetime.now(UTC).date())

    def search(
        self,
        question: str,
        property_id: str | None = None,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        if not question.strip():
            raise ValueError("question must not be empty")
        if property_id is not None and not property_id.strip():
            property_id = None
        if property_id and not is_property_id(property_id):
            raise ValueError(f"Unknown property_id {property_id!r}.")
        property_id = self._resolve_named_property(question, property_id)
        self._validate_cross_source_property_context(question, property_id)
        effective = date.fromisoformat(as_of) if as_of else self._today()
        expression = build_filter(property_id, effective)
        hits = self._transport(question.strip(), expression, self._page_size)
        allowed = [hit for hit in hits if _hit_in_scope(hit, property_id, effective)]
        result: dict[str, Any] = {
            "results": [
                {"snippets": list(hit.snippets), "reference": _reference(hit)} for hit in allowed
            ],
            "references": [_reference(hit) for hit in allowed],
            "filter": expression,
            "as_of": effective.isoformat(),
        }
        if len(allowed) != len(hits):
            result["out_of_scope_results_dropped"] = len(hits) - len(allowed)
        if property_id:
            result["property"] = {
                "property_id": property_id,
                "official_name": official_property_name(property_id),
            }
        return result

    def search_json(self, question: str, property_id: str | None = None, as_of: str | None = None) -> str:
        return json.dumps(self.search(question, property_id, as_of), ensure_ascii=False)

    def _resolve_named_property(self, question: str, property_id: str | None) -> str | None:
        named = named_property_ids(question)
        if not named or property_id in named:
            return property_id
        if self._confirmation.search(question):
            raise ValueError(
                f"The named hotel conflicts with the property confirmed from {self._confirmation_source}."
            )
        if len(named) != 1:
            raise ValueError("Choose one named hotel per knowledge lookup.")
        return named[0]

    def _validate_cross_source_property_context(self, question: str, property_id: str | None) -> None:
        normalized = question.casefold()
        if "reservation" not in normalized or "property" not in normalized:
            return
        match = self._confirmation.search(question)
        marker = f"Confirmed from {self._confirmation_source}: HTL-###"
        if match is None:
            raise ValueError(
                "Cross-source reservation property lookup rejected: first wait for the data "
                f"result, then retry with the exact marker '{marker}'."
            )
        confirmed = match.group(1).upper()
        if property_id != confirmed:
            raise ValueError(
                "Cross-source reservation property lookup rejected: property_id must exactly "
                f"match the confirmed identifier {confirmed}."
            )


def _hit_in_scope(hit: SearchHit, property_id: str | None, as_of: date) -> bool:
    data = hit.struct_data
    try:
        valid_from = date.fromisoformat(str(data["valid_from"]))
        valid_to = date.fromisoformat(str(data["valid_to"]))
    except (KeyError, ValueError):
        return False
    if not valid_from <= as_of <= valid_to:
        return False
    if property_id is None:
        return True
    return data.get("property_id") in (property_id, SHARED_PROPERTY_ID)


def _reference(hit: SearchHit) -> dict[str, Any]:
    data = hit.struct_data
    property_id = data.get("property_id")
    return {
        "id": hit.id,
        "document_id": data.get("document_id", hit.id),
        "title": data.get("title"),
        "source_path": data.get("source_path"),
        "property_id": property_id,
        "property_name": PROPERTY_NAMES.get(str(property_id), "All hotels"),
        "doc_type": data.get("doc_type"),
        "valid_from": data.get("valid_from"),
        "valid_to": data.get("valid_to"),
    }


def discovery_engine_transport(
    serving_config: str,
    *,
    client: Any | None = None,
    location: str = "global",
) -> SearchTransport:
    """Live transport over google-cloud-discoveryengine `SearchServiceClient.search`.

    `serving_config` is the full resource name, e.g.
    projects/P/locations/global/collections/default_collection/engines/E/servingConfigs/default_search.
    """
    from google.cloud import discoveryengine_v1 as discoveryengine

    if client is None:
        options = None
        if location != "global":
            options = {"api_endpoint": f"{location}-discoveryengine.googleapis.com"}
        client = discoveryengine.SearchServiceClient(client_options=options)

    def transport(query: str, expression: str, page_size: int) -> list[SearchHit]:
        request = discoveryengine.SearchRequest(
            serving_config=serving_config,
            query=query,
            filter=expression,
            page_size=page_size,
            content_search_spec=discoveryengine.SearchRequest.ContentSearchSpec(
                snippet_spec=discoveryengine.SearchRequest.ContentSearchSpec.SnippetSpec(
                    return_snippet=True
                )
            ),
        )
        response = client.search(request)
        hits: list[SearchHit] = []
        for item in response.results:
            document = item.document
            struct = dict(document.struct_data or {})
            derived = dict(document.derived_struct_data or {})
            snippets = tuple(
                str(s.get("snippet", "")) for s in derived.get("snippets", []) if s.get("snippet")
            )
            hits.append(SearchHit(id=document.id, struct_data=struct, snippets=snippets))
            if len(hits) >= page_size:
                break
        return hits

    return transport
