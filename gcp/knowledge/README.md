# Hotel knowledge corpus for Agent Search

This package does two things:
- It turns the ~95 synthetic hotel documents in `foundryiq-docs/` into an import set for an
  Agent Search (Vertex AI Search / Discovery Engine) data store.
- It provides the filter-enforcing search wrapper the agent uses
  (`hotel_knowledge/search.py`).

## Build the import set (offline)

```bash
gcp/.venv/bin/python gcp/knowledge/ingest.py --dry-run --bucket YOUR_BUCKET
```

This writes the following to `gcp/knowledge/build/`, which is gitignored:
- `html/*.html`: the document content.
- `documents.jsonl`: one Discovery Engine `Document` per line. Each line has `id`,
  `structData`, and `content.uri` (`gs://BUCKET/hotel-knowledge/html/...`, `text/html`).
- `schema.json`: the field schema.

Each document carries this metadata:
- `property_id`: a hotel ID, or `chain-wide`.
- `doc_type`.
- `valid_from` / `valid_to`: ISO dates.
- `valid_from_key` / `valid_to_key`: integer `YYYYMMDD` keys used for filtering.
- `title`, `locale` and `source_path`.

The verified dry run produced 95 records:

| doc_type | count |
|---|---|
| dining_local | 20 |
| property_faq | 20 |
| dated_notice | 20 |
| property_profile | 20 |
| guest_policy | 15 |

15 of the 95 records are chain-wide.

## Filter enforcement

`KnowledgeSearch.search(question, property_id, as_of)` builds the filter in code. The model
never writes it.

- It always sends the validity window: `valid_from_key <= D AND valid_to_key >= D`.
- When a hotel is known, it also sends `AND property_id: ANY("HTL-x", "chain-wide")`.
- The property ID is validated against the hotel catalog, which rules out filter injection.
- Any returned result outside the property or date scope is dropped and counted.
- The function returns citations (title, URI, property, validity).

Filter syntax: https://docs.cloud.google.com/generative-ai-app-builder/docs/filter-search-metadata

## Live setup (requires billing; not yet run)

1. Create a generic search data store with `CONTENT_REQUIRED`, using
   `DataStoreServiceClient.create_data_store`. The Python sample is at
   https://docs.cloud.google.com/generative-ai-app-builder/docs/create-data-store-es
   Use the data store ID `hotel-knowledge` in location `global`.
2. Upload the content and import it:
   ```bash
   gcp/.venv/bin/python gcp/knowledge/ingest.py --bucket YOUR_BUCKET --data-store hotel-knowledge
   ```
   This uploads `html/` and `documents.jsonl` to GCS. It then calls `import_documents` with
   `data_schema="document"` and `FULL` reconciliation. Data format reference:
   https://docs.cloud.google.com/generative-ai-app-builder/docs/prepare-data
3. Mark `property_id`, `doc_type`, `valid_from_key` and `valid_to_key` as indexable (filterable)
   in the data store schema. You can do this in the console or with the Schema API, using
   `build/schema.json` as the guide. The exact `schema.json` annotation keys for the Schema
   API have not been verified against a live data store.
4. Create a search engine (app) on the data store with `EngineServiceClient.create_engine`
   (`solution_type=SOLUTION_TYPE_SEARCH`, `data_store_ids=["hotel-knowledge"]`). This class
   and these fields were checked in google-cloud-discoveryengine 0.20.8. Name the engine
   `hotel-knowledge-app`, or set `HOTEL_KNOWLEDGE_ENGINE_ID` for the agent.

The agent searches
`projects/P/locations/global/collections/default_collection/engines/ENGINE/servingConfigs/default_search`.
You can override this with `HOTEL_KNOWLEDGE_SERVING_CONFIG`.

Snippets are requested; Enterprise-tier extractive answers and summaries are not used.
