# Fabric vs. Azure Databricks vs. Google Cloud for the hotel estate

This compares the three platforms for the hotel data estate in this repository, organized in four
layers:

1. **Data platform**: ingestion, transformation, governance, lineage, forecasting and BI.
2. **Enterprise context**: governed data answering business questions in an enterprise assistant.
3. **Agent platform and continuous improvement**: build, deploy, evaluate and improve an agent.
4. **Data-to-AI integration**: the hand-offs from governed tables to assistants and custom agents.

Status of evidence:

- **Fabric:** live estate in this repo. "Verified" means observed on the live workspace and recorded
  in this repo's docs ([comparison](https://github.com/mcasalaina/hotel-agent-a365/blob/mcasalaina-databricks-migration/docs/genie-vs-fabric-data-agent-comparison.md)).
- **Databricks:** being built on the `mcasalaina-databricks-migration` branch. Cells marked
  **PENDING (Databricks live results)** must be filled from that branch's evidence.
- **Google Cloud:** design and estimate only ([migration design](gcp-like-for-like-migration.md),
  [cost estimate](gcp-cost-estimate.md)). Nothing was provisioned, so every GCP cell is
  **documented, not tested**.

All three should use the same data snapshot: the deterministic output of
`scripts/generate_hotel_data.py --scale full` (2,008,297 rows, 20 properties) and the same
answer key. Scores are only comparable on the same snapshot.

## Layer 1: Data platform

**Workflow.** The equivalent of this repo's notebook sequence: load the generated CSVs into
governed tables (`HotelInitialLoad`), validate them (`HotelValidation`), refresh aggregates
(`HotelAggregateRefresh`), publish the two-page report, and add standard platform checks: a
property-scoped row filter and hidden guest PII for a test user, lineage, an occupancy forecast
from `property_daily_metrics`, and a no-touch refresh when new reservation rows arrive.

| Criterion | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Landing and bronze | OneLake Files; materialized lake views can read files | Unity Catalog volume; Auto Loader / `read_files` | Cloud Storage bucket; external table or load job |
| Declarative cleaning with dropped-row counts | Materialized lake views with constraints that drop rows | Lakeflow expectations (`expect_or_drop`) | Dataform assertions flag rows; dropping and counting rejects is hand-written SQL |
| Scheduling and incremental refresh | MLV schedules; pipelines | Lakeflow Jobs | Dataform schedules, Cloud Scheduler, Workflows |
| AI help for pipelines | Copilot in notebooks (Preview) | Genie Code | Data Engineering Agent (GA); it writes Dataform code but does not run or schedule it |
| Row-level security | OneLake security roles | ABAC row filters | Row access policies; not available on Standard edition |
| PII protection | OneLake column-level security (hides the column) | Column masks | Policy tags (hide) or dynamic masking (mask) |
| Per-viewer BI enforcement | Direct Lake on OneLake | AI/BI dashboard published with individual data permissions | Data Studio viewer's credentials (viewers need Google identities; Data Studio is not supported by Workforce Identity Federation) |
| Lineage granularity | Item and table level; no documented column level | Table and column level | Table and supported column level; appears within 30 minutes to 24 hours; 30-day retention |
| Forecasting | AutoML forecasting | AutoML serverless forecasting (Public Preview) | BigQuery ML `ARIMA_PLUS` (GA); `AI.FORECAST` with TimesFM 2.5; TimesFM 3.0 Preview |
| Hotel estate status | Verified: two lakehouses, 9 notebooks, Direct Lake model (OCC 73.26%, Completed Stay Count 117,539, Room Revenue about $2.79bn), two-page report | PENDING (Databricks live results): load counts, metric-view results vs. the model | Design: BigQuery datasets, Dataform, Cloud Run actions, Data Studio or Looker |
| Data estate cost, one month at demo usage | F2 list $262.80 always on (less when paused) | ~$35–70 estimate; PENDING (Databricks live results) | $9–373, expected $82 ([estimate](gcp-cost-estimate.md)) |

**Measures to record on all three:** time to first governed table (hands-on and waiting time
separately, with provisioning timed apart from product time); steps and distinct UI surfaces;
correctness against the answer key (row counts, rejected rows by rule, KPI values); minutes from
policy saved to enforcement observed, in SQL, a notebook and the dashboard; lineage depth per hop
(none, item, table, column) and its latency; forecast holdout error (MAPE or sMAPE) on the same
series and horizon; whether the incremental rerun updated the dashboard with no manual step;
failures and blockers; metered consumption at list price, with licenses listed separately.

## Layer 2: Enterprise context

**Workflow.** Ask the demo questions in [genie-vs-fabric-data-agent-demo-outline.md](https://github.com/mcasalaina/hotel-agent-a365/blob/mcasalaina-databricks-migration/docs/genie-vs-fabric-data-agent-demo-outline.md)
and the 7 isolation checks in `fabric/data-agent/draft/quality-gates.json` through each platform's
data agent and enterprise assistant, as a full-access user and as a property-restricted user.

| Criterion | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Assistant front end | Microsoft 365 Copilot; Fabric data agent in the Agent Store | Genie in Microsoft 365 Copilot (plugin) and the Genie Teams app; Genie One | Gemini Enterprise. No documented Teams app or Copilot plugin |
| Governed answer engine | Fabric Data Agent over lakehouses and the semantic model | Genie Agent over Unity Catalog tables and metric views | Conversational Analytics data agent over BigQuery tables, views and graphs, or over Looker Explores |
| Shared measure layer | DAX semantic model | Metric views | LookML, or SQL views plus verified queries |
| Curation tools | Agent and per-source instructions, descriptions, few-shots, Topics; model verified answers (Prep for AI) | Instructions, descriptions, synonyms, entity matching, example SQL, trusted assets | System instructions, descriptions, synonyms, glossary terms, verified queries |
| Security trimming | User's permissions on each source | User's Unity Catalog permissions | Chatting user's BigQuery permissions; Looker agents use the Looker API user |
| Explainability | Run steps with query; MCP result CSV and deep link | Generated SQL; Agent mode citations | Generated SQL; job history. Conversation logs skip governed sources |
| Hotel estate status | Verified: published agent; 7 isolation checks passed over MCP on 2026-12-14 | PENDING (Databricks live results): Genie Agent, benchmarks, isolation checks | Design only |
| Usage cost meter | Fabric capacity | SQL warehouse DBUs; Genie free for people until 2027-01-31 | Data Cloud agent tokens ($3/$20 per 1M, billed from 2027-01-01) plus Gemini Enterprise seats |

**Measures:** numeric accuracy against reference SQL, separately for tuned and held-out
questions; consistency across three repeats; gap between the assistant path and the platform's
own native chat; leaked rows or values for a restricted user (target 0) and whether out-of-scope
questions are refused; quality of "why" answers scored blind; setup time with an equal curation
time cap; latency p50/p90; whether the answer shows the query or source; distinct billing meters
and cost per question, with seats listed separately.

## Layer 3: Agent platform and continuous improvement

**Workflow.** Reproduce this repo's hotel servicing agent (filtered document retrieval plus the
governed data tool), run the same evaluation set (the ASSERT suite and rubric evaluators in
`docs/`), fix one failure found in traces, and compare scores before and after. Use the same model
on all three.

| Criterion | Microsoft Foundry | Databricks Agent Bricks | Google Agent Platform |
| --- | --- | --- | --- |
| Build path | Prompt agents (portal) or hosted agents (code). This repo uses a Python hosted agent | Agent Bricks, Agent Framework code | ADK (code); Agent Studio (low code) |
| Runtime | Foundry Agent Service | Model Serving | Agent Runtime (API resource still `ReasoningEngine`), Cloud Run or GKE |
| Retrieval | Foundry IQ on Azure AI Search, with enforced property and date filters in this repo | Databricks AI Search | Agent Search or RAG Engine (metadata search Preview) |
| Tools | Foundry toolbox (MCP) | Unity Catalog functions, MCP | ADK `MCPToolset`, MCP Toolbox for Databases |
| Tracing | Foundry tracing, Application Insights | MLflow tracing | Agent observability (OpenTelemetry) |
| Evaluation | Foundry evaluations; this repo's ASSERT suite and rubric evaluators | MLflow evaluation | Agent Evaluation (prebuilt and custom LLM-judge metrics, online monitors) |
| Optimization | Foundry Agent Optimizer | MLflow prompt optimization | `adk optimize` / Agent Optimizer (stage not stated) |
| Hotel estate status | Verified: deployed hosted agent, ASSERT and rubric evaluations in `docs/` | Not in scope of the Databricks branch | Design only |
| Cost basis | Model tokens, Agent Service, AI Search | Model serving, Vector Search | Agent Runtime ($0.085/vCPU-hour), model tokens, Agent Search (free tier covers this corpus) |

**Measures:** time to first working agent; time from first call until its trace is visible and
what the trace shows; time to classify a failure's root cause; before and after scores (native and
a neutral external scorer); whether the platform proposed the fix; governance checklist (agent
identity, least-privilege tools, versioning and rollback, guardrails, registry and audit); cost per
100 test conversations; products, portals and preview features on the critical path.

## Layer 4: Data-to-AI integration

**Workflow.** Connect the governed hotel tables to the enterprise assistant and to the custom
agent, the way this repo's Foundry agent already reaches the Fabric Data Agent over MCP, and check
copies, permissions and traceability along the way.

| Criterion | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Custom agent to governed data | Foundry agent calls the published Data Agent MCP endpoint (verified in this repo) | Genie Agent MCP server or Conversation API | ADK agent calls the data agent through the Conversational Analytics API, A2A (Preview) or the managed MCP endpoint (GA) |
| Cross-vendor hand-off | n/a (native) | Mirrored catalog or DirectQuery into Fabric | Foundry agent to the managed MCP endpoint needs Google 3-legged OAuth per user (untested) |
| Data copies | None inside Fabric | None inside Unity Catalog | None inside BigQuery; moving from OneLake requires a copy (OneLake is not a documented transfer source) |
| Identity | Entra ID end to end | Entra ID | Workforce Identity Federation for BigQuery and Looker; Data Studio unsupported; Gemini Enterprise users need Google or federated identities |
| Trace an answer to its source | Run steps and MCP deep link | Query history, Unity Catalog lineage, MLflow traces | BigQuery job history, Cloud Audit Logs, Knowledge Catalog lineage. Conversation logging does not record turns over sources with RLS or masking |
| Microsoft 365 / Teams | Agent Store, Copilot Studio | Copilot plugin, Teams app, Copilot Studio connector | None for publishing; Gemini Enterprise reads Microsoft 365 through connectors |
| Hotel estate status | Verified over MCP | PENDING (Databricks live results) | Design only |

**Measures:** permission integrity per question, persona and surface (any leak is a critical
fail), and whether each query ran as the end user or a shared identity; policies recreated outside
the source catalog; physical copies (target 0); consoles, connections, credentials, app
registrations and admin consents needed; whether an admin can trace one answer to its source table
and where the trail breaks; time from governed tables to the first correct answer in each surface;
accuracy and latency; lines of code; preview features on the critical path; cost meters touched.

## Summary of known gaps

| Gap | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Microsoft 365 and Teams publishing | Yes | Yes | **No** |
| Per-source instructions / Topics | Yes / Yes | No / No | No / No |
| DAX semantic model | Yes | No (metric views) | No (LookML or SQL) |
| Queryable graph over the entities | Built, but empty in this tenant | No | BigQuery Graph, usable by the data agent |
| Verified answers in the data agent | Model-owned only | Trusted assets | Verified queries |
| Column-level lineage | Not documented | Yes | Yes, with up to 24-hour delay |
| Declarative drop rules with counts | Yes | Yes | Hand-written SQL |
| Pipeline agent executes and schedules | Preview | Yes, with approval | No |
| Forecasting stage | Documented, no preview label | Public Preview | GA (`ARIMA_PLUS`) |
| Entra identity end to end | Yes | Yes | Partial (federation; not Data Studio) |
| Data-agent usage pricing | Capacity | Free for people until 2027-01-31 | Tokens from 2027-01-01, plus seats |

## Open items

- Fill every **PENDING (Databricks live results)** cell from the Databricks branch once its
  workspace is reachable and the warehouse, metric views, dashboard and Genie Agent are verified.
- The GCP column is documentation-based. If a GCP project is approved later, run the same
  isolation checks from `fabric/data-agent/draft/quality-gates.json` against the data agent's MCP
  endpoint and record real billing exports.
- Resolve the GCP documentation conflict on whether agent-generated GQL needs an Enterprise
  reservation.
