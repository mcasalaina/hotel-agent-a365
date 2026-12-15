# Fabric vs. Azure Databricks vs. Google Cloud for the hotel estate

This compares the three platforms for the hotel data estate in this repository. It follows the four
layers, planned workflows and scoring criteria of an internal evaluation plan. The plan itself is
not reproduced here. Its method is paraphrased in [How each layer is scored](#how-each-layer-is-scored),
and each layer below answers its measures for all three platforms.

1. **Data platform**: ingestion, transformation, governance, lineage, forecasting and BI.
2. **Enterprise context**: governed data answering business questions in an enterprise assistant.
3. **Agent platform and continuous improvement**: build, deploy, evaluate and improve an agent.
4. **Data-to-AI integration**: the hand-offs from governed tables to assistants and custom agents.

Status of evidence:

- **Fabric:** live estate in this repo. "Verified" means observed on the live workspace and recorded
  in this repo's docs ([comparison](https://github.com/mcasalaina/hotel-agent-a365/blob/mcasalaina-databricks-migration/docs/genie-vs-fabric-data-agent-comparison.md)).
  No formal tester run against the plan's measures has happened yet, so many Fabric cells say
  "not yet measured".
- **Databricks:** being built on the `mcasalaina-databricks-migration` branch. Cells marked
  **PENDING (Databricks live results)** must be filled from that branch's evidence.
- **Google Cloud:** design and estimate only ([migration design](gcp-like-for-like-migration.md),
  [cost estimate](gcp-cost-estimate.md)). Nothing was provisioned, so every GCP cell is
  **documented, not tested**.

All three should use the same data snapshot: the deterministic output of
`scripts/generate_hotel_data.py --scale full` (2,008,297 rows, 20 properties) and the same
answer key. Scores are only comparable on the same snapshot.

## How each layer is scored

Paraphrased from the evaluation plan.

**Report card.** Each tester scores each layer from 1 to 5 on seven dimensions:

1. Developer experience
2. Ease of completing the workflow
3. Capability
4. Integration
5. Cost and value
6. Continuous improvement
7. Differences a customer would notice

The scores sit next to measured results (time, steps, correctness against an answer key, security
enforcement, lineage, latency, cost). Each layer's measures are listed in its section below.

**Evidence to capture on every run:**

- A continuous screen recording with an on-screen timer, with separate recordings for the manual
  pass and the AI-assisted pass.
- Screenshots of each configuration: landed files, pipeline data-quality results, schemas and row
  counts next to the answer key, security policies, lineage at each hop, the BI identity setting,
  forecast or evaluation results.
- Timestamps for when each policy was saved and when enforcement was first observed.
- The same query run as an admin and as the restricted test user, in SQL, a notebook and the
  dashboard.
- Scheduler run history for the first run and the incremental rerun.
- Verbatim errors, every agent approval prompt and every agent refusal or limitation message.
- The billing or consumption export for the test window.
- A deviation log of every place a tester left the written steps.

**Fairness rules:**

- The same frozen data snapshot, checksums and answer key go on all three platforms.
- Account provisioning and approval time is recorded separately from product time. Friction from
  a locked-down corporate tenant is its own line item, not a product score.
- Preview features are allowed but flagged, with a GA-only fallback recorded.
- Every platform gets the same curation budget: a time cap, the same instruction text and the
  same number of example or verified queries. Curated examples come only from tuning questions,
  and held-out questions are scored separately.
- For agents, one model and one thinking setting are used everywhere, and optimizers may not
  change the model. Retrieval runs at native defaults. A neutral referee scorer outside all three
  platforms gives the primary cross-platform score, with native scores reported alongside.
- "Why" answers are scored blind by a reviewer who doesn't own the claim under test.
- Native paths and cross-vendor hand-off paths go on separate scorecards.
- For PII, both a hidden column and a masked value pass.
- Cost comes from metered consumption at list price. Seat and capacity licenses are listed
  separately, and both promotional and post-promotional pricing are reported.
- Real product differences are reported as findings, not neutralized.

## Layer 1: Data platform

**Planned workflow.** A data engineer turns raw hotel reservation files into governed tables,
trains an occupancy forecast and publishes a dashboard. Then new reservations land, and everything
should refresh with no manual step.

**How this repo runs it.** The equivalent of this repo's notebook sequence: load the generated CSVs
into governed tables (`HotelInitialLoad`), validate them (`HotelValidation`), refresh aggregates
(`HotelAggregateRefresh`) and publish the two-page report. Then add the plan's platform checks: a
property-scoped row filter and hidden guest PII for a test user, lineage, an occupancy forecast
from `property_daily_metrics`, and a no-touch refresh when new reservation rows arrive.

| Criterion | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Landing and bronze | OneLake Files; materialized lake views can read files | Unity Catalog volume; Auto Loader / `read_files` | Cloud Storage bucket; external table (picks up new files) or load job |
| Declarative cleaning with dropped-row counts | Materialized lake views with constraints that drop rows | Lakeflow expectations (`expect_or_drop`) | Dataform assertions flag rows; dropping and counting rejects is hand-written SQL |
| Scheduling and incremental refresh | MLV schedules; pipelines | Lakeflow Jobs | Dataform schedules, Cloud Scheduler, Workflows |
| AI help for pipelines | Copilot in notebooks (Preview) | Genie Code | Data Engineering Agent (GA); it writes Dataform code but does not run or schedule it |
| Row-level security | OneLake security roles | ABAC row filters | Row access policies; not available on Standard edition |
| PII protection | OneLake column-level security (hides the column) | Column masks | Policy tags (hide) or dynamic masking (mask) |
| Per-viewer BI enforcement | Direct Lake on OneLake | AI/BI dashboard published with individual data permissions | Data Studio viewer's credentials (viewers need Google identities; Data Studio is not supported by Workforce Identity Federation) |
| Lineage granularity | Item and table level; no documented column level | Table and column level | Table and supported column level; appears within 30 minutes to 24 hours; 30-day retention |
| Forecasting | AutoML forecasting | AutoML serverless forecasting (Public Preview) | BigQuery ML `ARIMA_PLUS` (GA); `AI.FORECAST` with TimesFM 2.5; TimesFM 3.0 Preview |
| Hotel estate status | Verified: two lakehouses, 9 notebooks, Direct Lake model (OCC 73.26%, Completed Stay Count 117,539, Room Revenue about $2.79bn), two-page report | PENDING (Databricks live results): load counts, metric-view results vs. the model | Design: BigQuery datasets, Dataform, Cloud Run actions, Data Studio or Looker |
| Data estate cost, one month at demo usage | F2 list $262.80 always on (less when paused) | ~$35–70 estimate; PENDING (Databricks live results) | $9–328, expected $37 with free Data Studio ([estimate](gcp-cost-estimate.md)) |

**Scored measures, answered**

| Measure (how the plan scores it) | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Time to first governed table (wall clock; hands-on and waiting time separate; provisioning separate) | Not yet measured. The load is scripted (`HotelInitialLoad`) | PENDING (Databricks live results) | Not tested |
| Steps, distinct surfaces and context switches | 5 surfaces in this repo: lakehouse, notebooks, semantic model, report, data agent | PENDING (Databricks live results) | Design uses 6: Cloud Storage, BigQuery Studio, Dataform, Knowledge Catalog, Cloud Scheduler, Data Studio. Looker adds a seventh |
| Correctness against the answer key (row counts, rejected rows by rule, KPI values; whether reject counts were native or hand-built) | Verified KPIs and validation (`HotelValidation`). Rejected-row counts are native with MLV constraints | PENDING (Databricks live results). Expectation drop counts are native | Expected achievable, but reject counts are hand-built SQL. The plan records that as an effort difference, not a correctness failure |
| Governance setup, then enforcement pass/fail in SQL, a notebook and the dashboard; minutes from policy saved to enforcement seen; BI identity mode needed | OneLake security RLS and CLS. Role changes take about 5 minutes; group changes take longer. Per-viewer BI needs Direct Lake on OneLake. Not yet measured on this estate | ABAC row filter and column mask (needs governed tags and admin rights). Dashboard must use individual data permissions. PENDING (Databricks live results) | Row access policy on `property_id`, plus a policy tag or masking policy on guest PII. Needs on-demand or Enterprise, not Standard. Data Studio needs viewer's credentials. Not tested |
| Lineage scored per hop (none / item / table / column): file to bronze, bronze to gold, gold to dashboard; lineage latency | Item and table. No documented column level | Table and column. A source referenced by path may show only path or table level | Table, plus column where supported. Load jobs give table level only. Latency 30 minutes to 24 hours; recapture rather than fail |
| Forecast: minutes to predictions; holdout MAPE or sMAPE on the same series and horizon; model registered and access-controlled; hand edits needed | AutoML forecasting (no preview label). Its docs don't show horizon or holdout fields, so the generated notebook may need edits | AutoML serverless forecasting (Public Preview), registered in Unity Catalog | `ARIMA_PLUS` (GA), one series per property, explicit horizon, plus `ML.EVALUATE` on the holdout. A TimesFM 2.5 comparator is optional |
| AI-assisted pass: prompts, corrections, code kept, approval prompts, steps the agent couldn't do | Copilot in notebooks (Preview) | Genie Code; asks approval before running code | Data Engineering Agent (GA); cannot run or schedule, so a person does both |
| No-touch incremental rerun: dashboard updated with no manual step (y/n); minutes from file drop to dashboard; forecast in the same schedule | Not yet run on this estate | PENDING (Databricks live results) | Design: external table plus Dataform schedule; retrain as a scheduled query. Not tested |
| Failures and blockers (count, admin or doc needed, time lost) | Recorded in this repo: the SQL endpoint needs a metadata refresh after Spark updates, and new Direct Lake models need a refresh before queries ([scripts/fabric/README.md](../scripts/fabric/README.md)) | PENDING (Databricks live results) | Unknown until tested |
| Cost and value at list price, licenses separate | F2 $262.80 a month always on. Power BI Pro for viewers is separate | ~$35–70 first month estimate; PENDING (Databricks live results) | Data estate $9–328, expected $37 a month with free Data Studio. Data Studio Pro ($9 per user) is optional |

## Layer 2: Enterprise context

**Planned workflow.** A regional hotel manager asks their enterprise assistant why revenue at one
hotel (for example HTL-010, Hotel Paris Left Bank) fell last quarter. They should get the right
answer, with sources, showing only the hotels they may see. The plan's question set mixes lookups
and aggregates, "why" questions with two planted drivers, synonym and ambiguity questions (including
a partial "last quarter"), and restricted-user probes. It splits them into tuning and held-out
halves.

**How this repo runs it.** Ask the demo questions in [genie-vs-fabric-data-agent-demo-outline.md](https://github.com/mcasalaina/hotel-agent-a365/blob/mcasalaina-databricks-migration/docs/genie-vs-fabric-data-agent-demo-outline.md)
and the 7 published-agent checks in `fabric/data-agent/draft/quality-gates.json` through each
platform's data agent and enterprise assistant. Run them as a full-access user and as a
property-restricted user. **Gap in the dataset:** the generator plants no revenue drivers yet.
The "why" measure needs two drivers added to the snapshot and its answer key, on all three
platforms at once.

| Criterion | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Assistant front end | Microsoft 365 Copilot; Fabric data agent in the Agent Store | Genie in Microsoft 365 Copilot (plugin) and the Genie Teams app; Genie One | Gemini Enterprise. No documented Teams app or Copilot plugin |
| Governed answer engine | Fabric Data Agent over lakehouses and the semantic model | Genie Agent over Unity Catalog tables and metric views | Conversational Analytics data agent over BigQuery tables, views and graphs, or over Looker Explores |
| Shared measure layer | DAX semantic model | Metric views | LookML, or SQL views plus verified queries |
| Curation tools | Agent and per-source instructions, descriptions, few-shots, Topics; model verified answers (Prep for AI) | Instructions, descriptions, synonyms, entity matching, example SQL, trusted assets | System instructions, descriptions, synonyms, glossary terms, verified queries |
| Security trimming | User's permissions on each source | User's Unity Catalog permissions | Chatting user's BigQuery permissions; Looker agents use the Looker API user |
| Explainability | Run steps with query; MCP result CSV and deep link | Generated SQL; Agent mode citations | Generated SQL; job history. Conversation logs skip governed sources |
| Hotel estate status | Verified: published agent; 7 published-agent checks passed over MCP on 2026-12-14 | PENDING (Databricks live results): Genie Agent, benchmarks, isolation checks | Design only |
| Usage cost meter | Fabric capacity | SQL warehouse DBUs; Genie free for people until 2027-01-31 | Data Cloud agent tokens ($3/$20 per 1M, billed from 2027-01-01) plus Gemini Enterprise seats |

**Scored measures, answered**

| Measure (how the plan scores it) | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Accuracy: % of questions numerically within ±0.5% of reference SQL, tuned and held-out separately | Not yet measured on the plan's question set. The 7 published-agent checks (routing, record boundaries, one model KPI) pass | PENDING (Databricks live results) | Not tested |
| Consistency: each question asked 3 times; % identical | Not yet measured | PENDING (Databricks live results) | Not tested |
| Orchestration penalty: accuracy gap between the assistant path and the platform's native chat | Copilot (Agent Store) vs. the data agent in Fabric | Copilot plugin or Teams app vs. Genie | Gemini Enterprise vs. the agent chat in BigQuery Studio |
| Security trimming: leaked rows or values for the restricted user (target 0); out-of-scope probes refused or empty | Not yet measured with a restricted persona. The 7 checks are not row-security tests | PENDING (Databricks live results) | Docs say queries run with the chatting user's BigQuery permissions. They don't say whether row policies and masking hold through Gemini Enterprise, so this is the key probe |
| Routing: % answered from the governed source without naming or @mentioning it | Depends on Copilot choosing the agent. Not yet measured | PENDING (Databricks live results) | Published data agent in Gemini Enterprise. Not tested |
| Driver quality: blind 1–5 rubric on whether "why" answers name both planted drivers | Blocked until drivers are planted | Blocked until drivers are planted | Blocked until drivers are planted |
| Setup effort: clock time to first correct answer; portals, admin roles, consents, preview gates; curation capped equally | Setup is scripted in `scripts/fabric/`. Clock time not yet measured | PENDING (Databricks live results) | Design: data agent, publish to Gemini Enterprise, three IAM roles per user group (Data Agent User, BigQuery Job User, Data Viewer) and identity federation. Not tested |
| Latency p50 and p90 per path | Not yet measured | PENDING (Databricks live results) | Not tested |
| Explainability: shows SQL, DAX, source or citations (Y/N) | Y | Y | Y |
| Cost: distinct meters and $ per question, promotional and post-promotional; seats separate | One consumption meter (capacity), plus a Microsoft 365 Copilot seat | SQL warehouse DBUs; people's Genie use free until 2027-01-31, then PENDING | BigQuery bytes plus data-agent tokens: about $0.08–0.20 per question after the trial ends 2026-12-31, plus a Gemini Enterprise seat |

## Layer 3: Agent platform and continuous improvement

**Planned workflow.** A developer builds and deploys a hotel guest-support agent, scores it on a
fixed test set, fixes one failure found in its traces and shows the before and after scores.

The plan's test set has 60 cases: document-only, tool-only, multi-step document plus tool,
out-of-scope, and ambiguous or adversarial. Each has a reference answer and an expected tool call.

The plan plants two defects:

- A superseded policy document sits next to its replacement.
- The baseline prompt gives no instruction to ask for a missing identifier.

**How this repo runs it.** Reproduce this repo's hotel servicing agent (filtered document
retrieval plus the governed data tool). This repo already maps to the plan's defects:

- The 95 hotel documents carry property and validity-window filters, which addresses the
  superseded-policy defect.
- The missing reservation ID is the identifier defect.

The existing evaluation sets are the ASSERT suite ([assert-evaluation.md](assert-evaluation.md))
and 20 classic interactions scored on 13 metrics ([hotel-classic-evals.md](hotel-classic-evals.md)).
A 60-case set with the plan's mix still has to be written. Use the same model on all three.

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
| Cost basis | Model tokens, Agent Service, AI Search. Metered lines about $292 a month, mostly an always-on AI Search S1 | Model serving, Vector Search | Agent Runtime ($0.085/vCPU-hour), model tokens, Agent Search (free tier covers this corpus). Whole agent estate on Gemini 4 Hydrogen $114.61 a month expected ($21–752), plus seats ([estimate](gcp-cost-estimate.md)) |

**Scored measures, answered**

| Measure (how the plan scores it) | Microsoft Foundry | Databricks Agent Bricks | Google Agent Platform |
| --- | --- | --- | --- |
| Provisioning time, kept apart from build time | Not recorded | Not in scope of the Databricks branch | Needs a project, billing and model enablement. Not tested |
| Time to first working agent (deployed endpoint answers one cited document question and one tool question); clicks and commands; path type | Hosted agent (code) deployed in this repo. Time not recorded | Not in scope | ADK on Agent Runtime (code) or Agent Studio (low code). Not tested |
| Time from first call until its trace is visible, plus a 0–5 checklist: retrieval span, tool arguments, tool result, tokens, latency | Foundry tracing and Application Insights. Not scored yet | Not in scope | Agent observability (OpenTelemetry). Not tested |
| Time to find a failed conversation and classify its root cause (retrieval, tool or instructions) | Not yet measured | Not in scope | Agent Evaluation groups failures by issue. Not tested |
| Before and after scores (native composite and neutral referee); pass count; tool-call accuracy | Native evaluations exist, including `tool_call_accuracy`. No referee run yet | Not in scope | Agent Evaluation (GA) with prebuilt and custom LLM-judge metrics. Not tested |
| Improvement loop: steps to a redeployed version 2; did the platform propose the fix; extra optimizer model needed; rollback possible | Foundry Agent Optimizer; agent versions. Not yet run | Not in scope | `adk optimize` refines root system instructions only (stage not stated). Not tested |
| Planted defects fixed (y/n each) | Superseded documents are already handled by enforced validity filters. Missing-ID behavior not yet scored | Not in scope | Not tested |
| Governance checklist (0–5): agent identity, least-privilege tools, versioning and rollback, guardrails, registry and audit | Agent 365 identity, toolbox scoping and versions are in use. Not formally scored | Not in scope | Agent Registry, Agent Gateway, service identities. Guardrails not assessed |
| Cost per 100 test conversations (model, retrieval, runtime, judge and optimizer tokens); distinct meters | Not yet measured | Not in scope | About $15 in model tokens per 100 five-turn conversations on Gemini 4 Hydrogen at LOW thinking (about $24 at the HIGH default) in the [estimate](gcp-cost-estimate.md), plus Agent Runtime and judge tokens |
| Products, portals, model families and preview features on the critical path | Foundry portal and SDK; preview features not yet tallied | Not in scope | Agent Platform, ADK, Model Garden, Cloud Storage; Agent Optimizer stage unknown |

## Layer 4: Data-to-AI integration

**Planned workflow.** Governed hotel reservation tables become answerable in the enterprise
assistant and in a custom agent, with no data copies, permissions kept and every answer traceable
to its source.

The plan sets these test conditions:

- Two test identities: one restricted to one property, one with full access.
- Guest email is masked or hidden.
- A fixed script of business questions plus two denial probes.
- Every expected answer is 25 rows or fewer.
- The same curation (instructions plus 5 examples) on every platform.

**How this repo runs it.** Connect the governed hotel tables to the enterprise assistant and to the
custom agent, the way this repo's Foundry agent already reaches the Fabric Data Agent over MCP.
Check copies, permissions and traceability along the way.

| Criterion | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Custom agent to governed data | Foundry agent calls the published Data Agent MCP endpoint (verified in this repo) | Genie Agent MCP server or Conversation API | ADK agent calls the data agent through the Conversational Analytics API, A2A (Preview) or the managed MCP endpoint (GA) |
| Cross-vendor hand-off | n/a (native) | Mirrored catalog or DirectQuery into Fabric | Foundry agent to the managed MCP endpoint needs Google 3-legged OAuth per user (untested) |
| Data copies | None inside Fabric | None inside Unity Catalog | None inside BigQuery; moving from OneLake requires a copy (OneLake is not a documented transfer source) |
| Identity | Entra ID end to end | Entra ID | Workforce Identity Federation for BigQuery and Looker; Data Studio unsupported; Gemini Enterprise users need Google or federated identities |
| Trace an answer to its source | Run steps and MCP deep link | Query history, Unity Catalog lineage, MLflow traces | BigQuery job history, Cloud Audit Logs, Knowledge Catalog lineage. Conversation logging does not record turns over sources with RLS or masking |
| Microsoft 365 / Teams | Agent Store, Copilot Studio | Copilot plugin, Teams app, Copilot Studio connector | None for publishing; Gemini Enterprise reads Microsoft 365 through connectors |
| Hotel estate status | Verified over MCP | PENDING (Databricks live results) | Design only |

**Scored measures, answered**

| Measure (how the plan scores it) | Fabric | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Permission integrity per question, persona, surface and path (any leak is a critical fail); query ran as the end user or a shared identity | Not yet measured with a restricted persona | PENDING (Databricks live results) | Documented as the end user's BigQuery identity on the data-agent path. Not tested |
| Policies recreated outside the source catalog | None expected on the native path | PENDING (Databricks live results) | None expected inside BigQuery. A Foundry agent consuming it would rely on per-user Google OAuth rather than recreated policies |
| Physical copies (target 0; metadata mirrors and shortcuts counted separately) | 0 inside Fabric; the 7 `ops_` shortcuts are metadata | PENDING (Databricks live results) | 0 inside Google Cloud. 1 one-time copy to bring the data from Azure |
| Hand-offs: consoles, connections, credentials, app registrations, admin consents | Foundry project connection to the data agent; Agent 365 registration | PENDING (Databricks live results) | BigQuery Studio, Agent Registry or Gateway, Gemini Enterprise admin, IAM, workforce pool; an OAuth client for the custom-agent path |
| Can an admin trace one answer to its source table? (Y / Partial / N; tools needed; where the trail breaks) | Partial: run steps and deep link, item and table lineage | PENDING (Databricks live results) | Partial: job history, audit logs and lineage (3 tools). The conversation-log link breaks on governed sources |
| Time from gold tables to first correct governed answer, assistant and custom agent separately | Not yet measured | PENDING (Databricks live results) | Not tested |
| Accuracy (x of N per persona per surface) and median latency | Not yet measured | PENDING (Databricks live results) | Not tested |
| Lines of custom code or config; elevated roles needed | The Foundry toolbox and agent code are in this repo | PENDING (Databricks live results) | ADK agent code, or low code if a no-code builder can call a data agent (not verified) |
| Preview features on the critical path | Not yet tallied | Copilot plugin is Public Preview | A2A import (Preview) if cross-project; Agent Gateway labels vary |
| Cost meters touched | Capacity; Microsoft 365 Copilot seat | Warehouse DBUs; Genie promotion until 2027-01-31 | BigQuery, data-agent tokens, Gemini Enterprise seat; Looker if used |

## Report card: pre-test expectations

The plan's 1–5 report card, filled from documentation and this repo's live Fabric estate. **These
are not tester scores.** They show where each platform is expected to land and why, so testers know
what to probe. Databricks scores wait for the sibling branch's live results.

| Dimension | Fabric + Foundry | Azure Databricks | Google Cloud |
| --- | --- | --- | --- |
| Developer experience | 3. Works end to end, but spans many surfaces and needs metadata refreshes | PENDING (Databricks live results) | 3. Strong SQL-first tools; more products and a separate identity domain |
| Ease of completing the workflow | 3. Completed in this repo with documented workarounds | PENDING (Databricks live results) | 2–3. Hand-built reject counts, Google identities, agent publishing steps |
| Capability | 4. Per-source instructions, Topics, DAX model; no column lineage, empty graph | PENDING (Databricks live results) | 4. Verified queries, queryable graph, GA forecasting, column lineage; no per-source instructions or Topics |
| Integration | 5. Native Microsoft 365, Teams and Foundry MCP, verified | PENDING (Databricks live results) | 2. No Microsoft 365 or Teams publishing; per-user Google OAuth for outside agents |
| Cost and value | 3. One meter, but always-on capacity at $262.80 a month | PENDING (Databricks live results) | 3–4. Data estate about $37 a month pay-per-use; seats and Looker raise it |
| Continuous improvement | 4. Foundry evaluations, ASSERT, optimizer | PENDING (Databricks live results) | 4. Agent Evaluation GA, conversation logging (except governed sources), optimizer stage unclear |
| Customer-visible differences | Topics and Microsoft 365 reach; graph not yet usable | PENDING (Databricks live results) | Graph queries and verified queries; users leave Microsoft 365 for Gemini Enterprise |

## Ranked gaps

Ranked by likely customer impact for an organization that already uses Microsoft 365.

**Where Fabric and Foundry trail**

1. **Column-level lineage.** Databricks and Google document it. Fabric documents item and
   table lineage only.
2. **Usage pricing at low volume.** Fabric bills an always-on capacity ($262.80 a month for F2).
   People's Genie use is free until 2027-01-31, and Google bills per question (about $0.08–0.20
   after 2026-12-31). The gap may reverse at higher volume. Not measured.
3. **AI help for pipelines.** Copilot in Fabric notebooks is Preview. Google's Data Engineering
   Agent is GA, though it can't run pipelines.
4. **Queryable graph.** Google's data agent can query a BigQuery property graph. The Fabric graph
   model is built but empty in this tenant.
5. **Forecast setup.** BigQuery ML takes an explicit horizon and holdout. The Fabric AutoML
   docs don't show those fields (unverified until tested).
6. **Security propagation delay.** OneLake role changes take about 5 minutes and group changes
   longer, and per-viewer BI needs a specific Direct Lake mode.

**Where Google Cloud trails**

1. **No Microsoft 365 or Teams publishing.** Users must work in Gemini Enterprise.
2. **Identity.** Users need Google or federated identities, and Data Studio doesn't support
   Workforce Identity Federation.
3. **No per-source instructions or Topics** in the data agent (Databricks has neither).
4. **Rewriting the semantic layer.** All 21 DAX measures move to LookML or SQL, and Looker has no
   public price.
5. **Data movement.** OneLake isn't a documented transfer source, so the data must be copied or
   regenerated.
6. **Effort gaps:**
   - Reject counts are hand-built.
   - The pipeline agent can't execute or schedule.
   - BigQuery transactions conflict at table level, which matters for the four write actions.
   - Conversation logs skip governed sources (a privacy safeguard), so traces go through job
     history instead.

**Where Databricks trails (documented; live results PENDING)**

- AutoML serverless forecasting is Public Preview.
- The Copilot plugin is Public Preview.
- There are no per-source instructions or Topics.

## Billing meters per governed answer

Fewer meters don't guarantee a lower total cost, so the table lists both.

| Platform | Meters touched to answer one governed question | Licenses listed separately | Cost at demo usage |
| --- | --- | --- | --- |
| Fabric | Capacity CU (one meter) | Microsoft 365 Copilot seat for the assistant; Power BI Pro for report viewers on F2 | F2 $262.80 a month, regardless of question count |
| Azure Databricks | SQL warehouse DBUs. People's Genie use is free until 2027-01-31; service principals are billed | Microsoft 365 Copilot seat if used through Copilot | ~$35–70 first month estimate; PENDING (Databricks live results) |
| Google Cloud | BigQuery bytes or slots, plus data-agent tokens | Gemini Enterprise seat; Looker if used | Data estate expected $37 a month; about $0.08–0.20 per question in tokens; Gemini Enterprise seats $30–100 a month each ([estimate](gcp-cost-estimate.md)) |

## Open questions the plan raises, answered for Google Cloud

- **Looker or BigQuery data agent?** Looker conversational analytics over LookML is the closer
  match to a semantic model, but it needs an annual contract with no public price (assumed
  $36k–$64k for 12 months in the estimate). Recommendation: score the BigQuery data agent over SQL
  views with verified queries as the primary path, and add Looker as an optional track only if a
  license exists.
- **Promotional pricing.** Report both. Google's data-agent trial ends 2026-12-31. Genie use by
  people is free until 2027-01-31, and Looker conversational analytics promotional access ends the
  same day.
- **Same model everywhere.** The cost estimate prices Gemini 4 Hydrogen, the intended model for a
  Google build. Hydrogen runs only on Google, so a same-model comparison run needs a model offered
  on all three platforms, priced separately.
- **A Google cross-vendor hand-off leg.** The documented routes are BigLake Iceberg or Delta
  external tables, and BigQuery Omni on Azure (Enterprise only; it can't read OneLake). Both are
  untested, so keep this leg out of scope unless a Google Cloud project is approved.
- **Shared dataset.** Use this repo's full-scale snapshot. Any plan that assumes a different hotel
  or reservation count must be reconciled to it before scoring, and the planted revenue drivers
  for Layer 2 must be added to it.

## Open items

- Fill every **PENDING (Databricks live results)** cell from the Databricks branch once its
  workspace is reachable and the warehouse, metric views, dashboard and Genie Agent are verified.
- Run the "not yet measured" Fabric measures with a property-restricted persona and the plan's
  question set.
- The GCP column is documentation-based. If a GCP project is approved later, run the same
  checks from `fabric/data-agent/draft/quality-gates.json` against the data agent's MCP endpoint
  and record real billing exports.
- Resolve the GCP documentation conflict on whether agent-generated GQL needs an Enterprise
  reservation.
