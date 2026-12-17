# BigQuery Conversational Analytics data agent

This folder ports the Fabric `HotelOperationsAgent` (`fabric/data-agent/`) and the Databricks Hotel Operations Genie space (`databricks/build_genie.py`) to a Conversational Analytics API data agent (`geminidataanalytics`, v1).

The agent reads BigQuery tables and views in `hotel_operations`, `hotel_guest_services` and `hotel_semantic`. It can also reference the `hotel_graph` property graph.

## Status

The `geminidataanalytics` API isn't enabled because the project has no billing account, so the agent has not been created and nothing in this folder has called the API.

What has been checked offline or against BigQuery:

- The spec builds, and offline tests cover the request shapes.
- All 42 example queries pass a BigQuery dry run (`validate_examples.py`) and run successfully (`--run`) against the live tables.
- All 40 referenced tables and views exist. The offline column lists match the live schemas.
- The `hotel_graph` property graph exists. A `GRAPH_TABLE` dry run succeeds.

## Files

| File | Purpose |
|---|---|
| `build_agent.py` | Renders the agent spec from the Fabric draft, Topics, schema descriptions, few-shots and Genie acronyms. Writes `agent.json`. |
| `agent.json` | Committed render, using the `PROJECT_ID` placeholder. Its `dataAgentId` is `hotel-operations-data-agent`. |
| `deploy.py` | Idempotent deploy over REST using ADC (see [Deploy flow](#deploy-flow)). |
| `chat.py` | Asks the agent a question, statelessly or in a stateful conversation. Prints the answer, generated SQL and result rows. |
| `quality_gates.py` | Runs 7 Fabric isolation checks and 5 guardrail checks against the live agent. |
| `validate_examples.py` | Dry-runs every `exampleQueries` SQL in BigQuery, or executes it with `--run`. |
| `common.py` | Config, regional endpoint, resource names and the ADC session. |

`deploy.py` is idempotent. It sends a GET for the agent first. If that returns 404, it sends `POST dataAgents:createSync?dataAgentId=`. Otherwise it sends `PATCH {name}:updateSync?updateMask=displayName,description,labels,dataAnalyticsAgent`.

By default it reads each referenced table's schema from BigQuery and fails if any table is missing. `--allow-missing` drops missing tables instead. `--graph auto` attaches `propertyGraphReferences` only when `hotel_graph` exists.

## Usage

Run these from the repository root with the shared venv. They read `gcp/config.json`.

```bash
gcp/.venv/bin/python -m gcp.data_agent.build_agent           # re-render agent.json
gcp/.venv/bin/python -m gcp.data_agent.validate_examples     # dry-run the 42 example queries (--run to execute)
gcp/.venv/bin/python -m gcp.data_agent.deploy --dry-run      # print the GET/create/update requests
gcp/.venv/bin/python -m gcp.data_agent.deploy                # create or update the agent (one command once billing exists)
gcp/.venv/bin/python -m gcp.data_agent.chat "Which hotel is HTL-004?"
gcp/.venv/bin/python -m gcp.data_agent.chat --conversation demo-1 "And its pool hours?"
gcp/.venv/bin/python -m gcp.data_agent.quality_gates         # 12 checks; --list prints them
```

## Prerequisites

None of these steps have been performed. The project owner must do them:

1. Link a billing account.
2. Enable the APIs `geminidataanalytics.googleapis.com`, `cloudaicompanion.googleapis.com` (used for stateful conversations) and `bigquery.googleapis.com`.
3. Grant the deploying principal `roles/geminidataanalytics.dataAgentCreator`. The creator becomes the owner of the agent it creates.
4. Grant principals who chat with the agent these roles:
   - `roles/geminidataanalytics.dataAgentUser`, or the stateless chat role `roles/geminidataanalytics.dataAgentStatelessUser`.
   - `roles/cloudaicompanion.user`, needed for stateful chat.
   - `roles/bigquery.jobUser` on the project.
   - `roles/bigquery.dataViewer` on the three datasets.
5. Run `gcloud auth application-default login`.

Role IDs are from the [access-control page](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/access-control), accessed 2026-12-16.

The API queries BigQuery with the caller's credentials. Selecting tables in the agent spec doesn't restrict access, so data access is enforced by BigQuery IAM.

## API surface used

Verified on 2026-12-16 against https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/ (overview, REST reference and the HTTP build-agent guide).

**Endpoint.** The regional endpoint is `https://geminidataanalytics-us-east4.googleapis.com/v1/projects/{p}/locations/us-east4`. The location in the path must match the endpoint, and us-east4 is on the documented regional list.

**Data agents.** The deploy uses these calls:
- `dataAgents:createSync` (`dataAgentId` query parameter).
- `{name}:updateSync` (PATCH with `updateMask`).
- `GET {name}`.

The long-running `create` and `patch` operations also exist.

**Agent context.** The spec sets `dataAnalyticsAgent.publishedContext`:
- `systemInstruction`: YAML following the documented template keys `system_instruction`, `tables` and `additional_descriptions`.
- `datasourceReferences.bq.tableReferences`: `projectId`, `datasetId`, `tableId` and `schema` with descriptions.
- `datasourceReferences.bq.propertyGraphReferences`: optional, added when the graph is attached.
- `exampleQueries`: `naturalLanguageQuestion` and `sqlQuery`.
- `glossaryTerms`: `displayName`, `description` and `labels`.
- `options.datasource.bigQueryMaxBilledBytes`: set to 10 GiB.
- `options.analysis.python.enabled`: set to false.

**Chat.**
- Stateless chat: `POST {parent}:chat` with `dataAgentContext.dataAgent`.
- Stateful chat: create the conversation with `POST {parent}/conversations?conversationId=` (body `{agents, name}`), then call `:chat` with `conversationReference`.
- The response is a streamed JSON array of `Message` objects, each carrying `systemMessage.text`, `.data.generatedSql`, `.data.result`, and so on.

**Product notes.**
- BigQuery and Looker are separate datasource types. This agent uses BigQuery only.
- The docs describe a free trial of the API that ends 2026-12-31. Check current pricing before you rely on that.

## Contents (current render)

| Item | Count | Source |
|---|---:|---|
| Table and view references | 40 | 12 `hotel_operations` tables, 22 `hotel_guest_services` tables (including 6 `agg_*` tables), 6 `hotel_semantic` KPI views. The `ops_*` shortcut views are excluded. |
| `systemInstruction` | 20,630 characters | 1 `system_instruction`, 7 `tables` entries, 27 `additional_descriptions` (13 of them translated from Topics) |
| `exampleQueries` | 42 | All 42 Fabric/Genie few-shots. 21 lakehouse T-SQL queries are machine-translated to GoogleSQL. 21 semantic-model and ontology queries are hand-rewritten against the `hotel_semantic` views and SQL joins. |
| `glossaryTerms` | 61 | Genie acronyms, governed measures (`gcp/semantic/measures.json`) and domain terms |
| Join hints | 8 | The ontology relationships (same as Genie's 8 join specs), stated as join keys in the instructions |

## Fabric Topics to Conversational Analytics

Fabric Topics (`fabric/data-agent/topics/*.md`) scope routing guidance to a source. Conversational Analytics has no Topic object, so each Topic section becomes an `additional_descriptions` entry tagged `[hotel-operations topic]` or `[hotel-guest-services topic]`.

| Fabric Topic semantics | Conversational Analytics mapping | Native? |
|---|---|---|
| Per-source instructions | Text in `systemInstruction.additional_descriptions` | Encoded in instructions |
| Column and table descriptions (`schema-descriptions.json`) | `tableReferences[].schema.description` and `fields[].description` | Native |
| Per-source few-shot examples | `exampleQueries` (one flat list) | Native, but not scoped to a source |
| Glossary and acronyms | `glossaryTerms` | Native |
| Source routing (which lakehouse owns which fact) | Dataset authority rules in `system_instruction` | Encoded in instructions |
| Semantic model measures (DAX/MEASURE) | Governed formulas in the glossary, plus plain SQL aggregates over the `hotel_semantic` views | Encoded; there is no MEASURE() |
| Ontology/GQL source | Optional `propertyGraphReferences`. Instructions require explicit SQL joins. | Partly native |
| Temporal boundary 2026-11-08 | Instruction rules plus example SQL with `DATE '2026-11-08'` | Encoded in instructions |

## Gaps vs Fabric and Genie

| Gap | Effect |
|---|---|
| The CA API isn't enabled (no billing) | The agent hasn't been deployed or chatted with. Quality gates and benchmarks against the agent haven't run. |
| Fabric isolates each source (lakehouse, semantic model, ontology) in its own agent datasource. CA uses one context. | Routing is advisory text, not enforced. |
| No native Topics | Topic text is folded into the instructions. Examples aren't scoped to a source. |
| No MEASURE / DAX evaluation | KPIs are SQL `SUM`/`SAFE_DIVIDE` over the semantic views. The formulas are documented in the glossary. |
| Relationships are documented in the YAML instructions, not a structured join object | There is no equivalent of Genie's `join_specs`. |
| Table selection isn't a security boundary | BigQuery IAM (dataViewer per dataset) governs access. PII guardrails are instruction-level only. Fabric is the same. |
| The `ops_*` views are excluded from the agent | Same intent as Fabric's "don't use shortcuts as authority". |
| Source inconsistency: acronyms LGR/LSR/LCR (Fabric "Lyrenza" naming) vs HGR/HSR/HCR | Both forms are in the glossary. |
| Source inconsistency: the guest-services Topic's past boundary uses `check_in`, while the instructions and Genie use `check_out` | Follows the instructions and Genie (`check_out < DATE '2026-11-08'` for past stays). |
