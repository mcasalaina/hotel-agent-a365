# Databricks best-practices review: hotel guest-services agent

This review checks the Databricks build of the hotel guest-services agent and its data estate
against the official Databricks agent skills (`databricks@databricks-agent-skills` v0.2.71). Every
finding cites what a skill says. Evidence is either a file and line in this repository or a
read-only inspection of the live workspace on December 16, 2026 (UTC). Nothing was changed,
redeployed, run, or evaluated for this review.

Skills used: databricks-core, databricks-model-serving, databricks-ml-training (its
`genai-agents.md` reference, which model-serving points to for `ResponsesAgent` authoring),
databricks-mlflow-tracing, databricks-mlflow-evaluation, databricks-genie-agents,
databricks-metric-views, databricks-aibi-dashboards, databricks-unity-catalog,
databricks-vector-search, databricks-unity-gateway, databricks-jobs, databricks-serverless,
databricks-apps and databricks-apps-python, databricks-dabs, databricks-dbsql and
databricks-python-sdk.

## Summary

The build follows the skills well where it matters for a first version. Jobs run on serverless
with a performance mode chosen per workload. Vector Search filters are built from validated
scalars. Genie joins come from declared UC foreign keys. Metric views own the KPI formulas. The
agent's service principal is read-only in Unity Catalog, and its secret scope ACL is narrow.
The endpoint logs to an inference table. Evaluations use `mlflow.genai.evaluate` with UC
evaluation datasets and built-in scorers where they fit.

The main gaps are around the write path, deployment hygiene and evaluation coverage:

1. **The reservation write path isn't least-privilege.** The agent's service principal starts
   the `HotelReservationAction` job, but the job runs as its human owner. Because every asset
   lives under `/Shared/Hotel`, the `users` group inherits `CAN_MANAGE` on that job and on the
   Genie Agent, and `users` has `CAN_QUERY` on the endpoint. Any workspace user can change the
   notebook or the Genie instructions that the agent relies on, and the job then runs that code
   as the owner. Writes also need no human approval.
2. **The write tool often outlasts its own deadline.** The agent waits 270 seconds for the job.
   Seven of the last 13 job runs took longer (196 to 359 seconds). The agent then reports a
   failure while the reservation can still be committed.
3. **The version now serving all traffic hasn't been evaluated.** Version 4 switched the model
   to Qwen 3.5. The recorded evals cover versions 2 and 3 only.
4. **Auth is a long-lived service principal secret instead of declared resources.** The model is
   logged without `resources=[...]`, so there's no automatic passthrough auth, and the UC model
   version has no dependencies recorded.
5. **Pay-per-token `databricks-*` endpoints are being retired.** The agent's LLM and the Vector
   Search embedding model both use them. Under Enforce Unity Gateway, direct calls return 403.
6. **The Genie Agent is broad and lightly annotated.** It has 25 sources (the skill's target is
   5 or fewer), no per-column metadata, no sample questions, PII columns not hidden, only 7
   benchmarks, and a reference date that conflicts with the agent's "today".
7. **There's no deployment-as-code and no production monitoring.** Everything is deployed by
   custom REST scripts instead of a bundle, and no scorers run on production traces.

## Findings

Verdict: **follows**, **partial**, or **deviates**. Severity reflects impact on correctness,
security or operations, not effort.

### Guest agent: authoring, logging and serving

| Area | Skill and guidance | What we do (evidence) | Verdict | Severity | Recommended fix |
| --- | --- | --- | --- | --- | --- |
| Resource auth | ml-training `genai-agents.md`: "`resources=[...]` is mandatory for auto-passthrough auth" (serving endpoints, Vector Search indexes, UC functions). | `log_model` passes no `resources` (`databricks/guest_agent/deploy_agent.py:28-35`). The agent builds its own OAuth M2M client from `HOTEL_AGENT_CLIENT_ID` and `HOTEL_AGENT_CLIENT_SECRET` secrets (`agent.py:317-323`, `deploy_agent.py:39-43`). Live: model version 4 has `model_version_dependencies: null`. | deviates | medium | Declare `DatabricksServingEndpoint` (LLM), `DatabricksVectorSearchIndex`, `DatabricksGenieSpace` and `DatabricksSQLWarehouse` resources and drop the stored client secret. Keep a separate identity only for the write job (see write-path rows). |
| UC model aliases | ml-training: "Aliases, not stages … use movable `@prod`/`@challenger`". | The registered model has no aliases (live). `agents.deploy` is called with a raw version number (`deploy_agent.py:36-38`). | deviates | low | Set `@prod` after an eval gate passes and deploy from the alias, so rollback is one alias move. |
| Pre-deploy validation | ml-training: run `mlflow.models.predict(..., env_manager="uv")` before deploying to "surface failures early". | No pre-deploy predict; deployment happens straight after logging (`deploy_agent.py:27-45`). | deviates | low | Add a `mlflow.models.predict` smoke call with the input example before `agents.deploy`. |
| Deploy execution | ml-training: "`agents.deploy()` blocks for ~15 minutes — don't run it inline from the CLI. Submit as a serverless job". | Run inline from a local script (`deploy_agent.py:15-46`). | partial | low | Wrap logging and deploy in a serverless job or bundle task. |
| Scale to zero | model-serving: "Scale-to-zero isn't recommended for production." | `scale_to_zero=True` (`deploy_agent.py:38`); live served entity has `scale_to_zero_enabled: true`. | partial | low | Fine for a demo. For a guest-facing pilot, keep one warm instance during business hours. |
| Stale served entities | model-serving: version swaps update `served_entities` and `traffic_config` together; the endpoint serves whatever entities it lists. | Live endpoint still lists versions 2 and 3 at 0% traffic next to version 4 at 100%. | partial | low | Remove the 0% entities, or keep only one as an explicit rollback target. |
| Foundation model access | model-serving: "Use Databricks Unity Gateway (databricks-unity-gateway) to manage access to foundation model endpoints." apps `model-serving.md`: "Built-in pay-per-token `databricks-*` foundation-model endpoints are being retired in favor of Unity Catalog model services … After the workspace enables Enforce Unity Gateway, an app that calls a retired endpoint … gets HTTP 403". | The LLM is `databricks-qwen35-122b-a10b` called on the legacy serving path (`agent_config.yaml:2`, `agent.py:330,353-355`). The knowledge index embeds with `databricks-gte-large-en` (live index spec). | deviates | medium | Call `system.ai.<model>` through a Unity Gateway model service, which also gives rate limits, fallbacks and inference logging per model. Check the embedding path in the same migration. |
| Endpoint governance | model-serving: AI Gateway on an endpoint covers "rate limits, usage tracking". | Live: inference table is enabled (`hotel_servicing_agent_payload`), usage tracking is disabled, no rate limits. | partial | low | Turn on usage tracking and a per-user rate limit on the agent endpoint. |
| Streaming | ml-training: `ResponsesAgent` "supports streaming"; apps `agents.md`: an agent backend "must be a streaming endpoint". | `predict_stream` emits only completed output items and calls the LLM without streaming (`agent.py:349-371`). | partial | low | Stream text deltas from the LLM if a streaming client (Databricks App, Playground) is added. The Teams relay doesn't need it. |
| SDK usage | python-sdk: "Prefer SDK methods when available. Use `api_client.do` for new endpoints … complex operations … debugging". | Genie, Vector Search, jobs and SQL are all raw `api_client.do` calls with hand-written polling (`agent.py:153-167,188-224,293-309`). | partial | low | Use typed SDK calls (`w.genie`, `w.jobs.run_now`, `w.statement_execution`) or `VectorSearchRetrieverTool` (vector-search: "for agent tool-calling at runtime, use `VectorSearchRetrieverTool`"). |

### Write path (reservation tool and job)

| Area | Skill and guidance | What we do (evidence) | Verdict | Severity | Recommended fix |
| --- | --- | --- | --- | --- | --- |
| Job and Genie permissions | unity-catalog best practice 1: "Grant minimal access — apply least privilege." dabs: deploy to a `workspace.root_path` the intended principals can read, and manage resource permissions explicitly. | All assets are created under `/Shared/Hotel` (`databricks/workspace.py:17`, `deploy.py:121-125`). Live: `users` inherits `CAN_MANAGE` on the reservation job and on the Genie Agent; `users` has `CAN_QUERY` on the endpoint. | deviates | high | Move assets to a restricted folder. Grant `CAN_MANAGE` to an admin group only, `CAN_RUN` on Genie and `CAN_MANAGE_RUN` on the job to the agent service principal only. Limit `CAN_QUERY` to the Teams user group. |
| Job run-as identity | dabs: run a job as a group or service principal with `run_as`; jobs skill covers run-as as part of job settings. | Live: `HotelReservationAction` runs as its human owner. The agent's service principal only has `CAN_MANAGE_RUN` and `SELECT` in UC, so all writes execute with a person's identity. | deviates | high | Set `run_as` to a dedicated writer service principal with `MODIFY` on the reservation tables only. |
| Human approval for writes | apps `agents.md`: "Mutating tools require explicit approval by default (secure by default)"; tool calls run "as the user (OBO)". | The tool description says "An explicit request in the current conversation authorizes the requested action" (`agent.py:105-106`). No approval step; tools run as the service principal, not the Teams user. | deviates | medium | Add a confirm step before `manage_reservation` (a confirmation card in Teams), and record the requesting user on the trace and the job run. |
| Write latency and timeouts | serverless section 3 (performance mode) is applied correctly; apps-python: "Use Lakebase for transactional/low-latency; SQL warehouse for analytical queries." | `PERFORMANCE_OPTIMIZED` for action jobs (`workspace.py:162-163`). The agent waits 270 seconds (`agent.py:302-309`); the task timeout is 3,600 seconds (`workspace.py:166`). Live: 7 of the last 13 runs took 196 to 359 seconds, longer than the agent waits. | deviates | high | Move the write to a low-latency path (a UC Python function or Lakebase table called directly). If the job stays, return "pending" with the run ID instead of an error, and set the task timeout near the caller's deadline. |
| Job hygiene | serverless: "Tag every job you create for resource tracking." jobs: notifications, retries and timeouts are standard job settings. | Live: no tags, no email notifications, no health rules on the action jobs. `max_concurrent_runs: 1` with queueing on, so concurrent guests serialize. | partial | low | Add tags and failure notifications. Review whether one-at-a-time writes are intended. |

### Data tools: Genie and Vector Search

| Area | Skill and guidance | What we do (evidence) | Verdict | Severity | Recommended fix |
| --- | --- | --- | --- | --- | --- |
| Genie source scope | genie-agents `create-genie-agent.md`: "Keep the source set **focused**: 5 or fewer is a good target, 50 is the hard limit." | 25 sources: 19 tables and 6 metric views (`databricks/build_genie.py:130-156`; live). | partial | medium | Split by domain (operations, guest services, KPIs), or drop raw fact tables that metric views already cover. |
| Metric views registered as tables | genie-agents: "For a Metric View source, put the identifier in `data_sources.metric_views`". | Live: the 6 `hotel_*_kpis` metric views sit in `data_sources.tables`; `metric_views` is empty. | deviates | low | Register them as metric views so Genie applies `MEASURE()` semantics natively. |
| Raw facts next to metric views | metric-views Genie Rule 2: "Remove the raw base view from the Genie Agent once the metric view exists — keeping both exposes unaggregated rows and increases hallucination risk." | `property_daily_metrics`, `reservations` and other KPI inputs are exposed alongside the metric views built from them (`build_genie.py:140-155`). | partial | medium | Expose only metric views for KPI questions; keep raw tables only where row-level lookups are needed. |
| Per-column metadata and PII | genie-agents: "Populate `column_configs` … This is where most of the answer-quality tuning lives"; use `exclude` to hide "PII and other data the Agent's users should not see". | Live: 0 of 25 sources have `column_configs`. `guests.email` is exposed with no exclusion and no UC column mask. | deviates | medium | Add descriptions and synonyms on key columns, entity matching on categorical filters (property name, status, channel), and exclude or mask `email`. |
| Sample questions | genie-agents: sample questions are a standard surface. | Live: `config` is empty, no sample questions. | deviates | low | Add a handful of realistic guest-services questions. |
| Instruction placement | genie-agents: "Keep each fact in one surface"; improve guide flags "a text-instruction rulebook holding logic that belongs in metadata/snippets/joins". | A 3,000-character text instruction holds date rules, acronyms and routing (`build_genie.py:157-171`). The agent appends another 1,000-character directive to every question (`agent.py:55-72,243`). | partial | medium | Move stable rules into column descriptions, SQL snippets and metric view comments; keep only per-call context in the agent. |
| Reference date | genie-agents: business definitions must come from evidence, and assumptions must be stated so the user can correct them. | Genie hard-codes "The fixed business reference date is 2026-11-08" (`build_genie.py:162-165`), while the agent tells Genie today's real UTC date (`agent.py:128-145`). The two disagree about what "past" and "upcoming" mean. | deviates | medium | Use one date source. Either drop the fixed date from Genie or have the agent pass the fixture date. |
| Benchmarks | genie-agents improve guide: "Don't tune against a weak benchmark. If it's too small or mostly easy questions, recommend repair first"; native scoring uses `genie-create-eval-run`. | 7 benchmarks from the Fabric isolation checks (`build_genie.py:109-117`). Verification is a custom term-matching script (`databricks/verify_genie.py`), not a native eval run. | partial | medium | Grow to a representative set with checked SQL, including the agent's real question shapes, and run native benchmark evaluation after each change. |
| Genie joins | genie-agents: "define a join when there's real evidence: a declared **foreign key**". | Join specs mirror declared UC foreign keys (`build_genie.py:18-35`, `databricks/ontology.sql:27-42`). | follows | — | None. |
| Genie conversation use | genie-agents: "Start a new conversation for unrelated topics"; poll until `COMPLETED`, `FAILED` or `CANCELLED`. | One conversation per tool call, polled with a 240-second deadline (`agent.py:197-208`). | follows | — | None. |
| Vector Search filters | vector-search: "Take column names from a fixed allowlist … Pass scalar values, validated against an allowlist or a strict pattern … Never let untrusted input become a list." | Filter keys are fixed; `property_id` is validated by pattern before use; the list is built in code, not from input (`agent.py:180-190`). | follows | — | None. Note the skill's warning that filters are "not a security boundary". |
| Search mode | vector-search: use hybrid "when queries contain exact terms that must match — SKUs, error codes, proper nouns". | ANN only (`agent.py:188-191`). Questions often name properties and outlets. | partial | low | Try `query_type: "hybrid"` and compare retrieval quality. |
| Endpoint type | vector-search: Storage-Optimized is "up to 7x lower" cost and "better for most use cases unless you need <100ms latency, high QPS, Direct Access, or CONTINUOUS sync". | A Standard endpoint serves one 95-row triggered index (`databricks/build_knowledge.py:75`; live). | partial | low | Use Storage-Optimized; latency is dominated by the LLM and Genie anyway. |
| Retrieval spans | mlflow-evaluation `scorer-design.md`: `RetrievalGroundedness` requires RETRIEVER spans. | `search_hotel_knowledge` is a RETRIEVER span (`agent.py:169`), but it returns a JSON string, not document objects. No groundedness scorer runs, although the README records an answer with check-in times that aren't in the documents (`databricks/README.md:163-166`). | partial | medium | Return MLflow document objects from the retriever span and add `RetrievalGroundedness` to the eval suite. |

### Tracing, evaluation and monitoring

| Area | Skill and guidance | What we do (evidence) | Verdict | Severity | Recommended fix |
| --- | --- | --- | --- | --- | --- |
| Eval after change | mlflow-evaluation: "establish a baseline with a fixed dataset and scorers, change one thing, then run the same evaluation again." | `docs/databricks-agent-evals.md` scores versions 2 and 3 only; version 4 (Qwen) "hasn't been re-evaluated", but serves 100% of traffic (live). | deviates | high | Re-run both suites on version 4 before claiming results, and gate future deploys on the eval. |
| Scorer granularity | mlflow-evaluation `scorer-design.md`: "One criterion per scorer: split bundled requirements and avoid an 'overall quality' judge." | One judge call scores all 20 rubric dimensions and returns one Feedback per dimension (`evaluate_agent.py:153-168,232-248`). | partial | medium | Kept for Foundry parity, which is a fair reason. For Databricks-native tuning, split the hard-gate dimensions into their own scorers. |
| Score type | scorer-design: "Prefer boolean outputs … Use calibrated numeric scales only when justified." Strings such as `"not_applicable"` "can disappear from metrics". | 1 to 5 scores with a pass at 3 (`classic_scorers.py:22,155-167`); not-applicable rows return the string `"n/a"` (`classic_scorers.py:121-122`). | partial | low | Use boolean pass/fail for gates; follow the skill's not-applicable pattern and report coverage. |
| Judge model | mlflow-evaluation: "For Databricks judge models, prefer `databricks:/system.ai.<model>`." | Default judge is Azure OpenAI `gpt-5.4-mini` (`evaluate_agent.py:89-95,228`), held constant with the Foundry runs. | partial | low | Justified for cross-platform comparison. Add a `system.ai` judge run for Databricks-only regressions. |
| Judge alignment | scorer-design: "A first judge is a draft until checked against human standards"; judge alignment uses Review App labeling sessions. | No human labels, labeling sessions or alignment. | not implemented | medium | Label a small set in the Review App and align the hard-gate judges. |
| Dataset size | improve guide (shared principle): don't tune against a set that's "too small". | 10 customer, 24 rubric and 20 classic cases. | partial | low | Grow the sets with failures seen in Teams traffic. |
| Precomputed evaluation | mlflow-evaluation: precomputed mode evaluates supplied outputs or traces "without `predict_fn`". | Outputs and traces are captured once, then scored without rerunning the agent (`evaluate_agent.py:122-135,342-350`). UC evaluation datasets are registered (`evaluate_agent.py:138-150`). | follows | — | None. |
| Trace storage | mlflow-tracing `databricks.md`: "Use UC Delta tables by default. Tracking URI plus experiment alone means legacy workspace storage." | Live: the experiment has no UC trace location; traces use legacy experiment storage (`MLFLOW_EXPERIMENT_ID` set by `agents.deploy`). | partial | low | Bind a new experiment to a UC trace location and grant the endpoint identity the table privileges the skill lists. |
| Production monitoring | mlflow-evaluation `databricks-online-monitoring.md`: register scorers, then "**start** it with an explicit sampling configuration. Registration alone does not begin online scoring." | No scorer registration or sampling code in the repo. | not implemented | medium | Register Safety, RelevanceToQuery and a tool-error check on the experiment at a low sample rate. |
| Session and user context | mlflow-tracing session analysis: session traces share `mlflow.trace.session`. | Traces carry no session or user ID (`agent.py`); the Teams relay sends one turn at a time. | not implemented | low | Tag each trace with the Teams conversation ID and user, which also helps the write-path audit. |

### Data estate: metric views, dashboard, warehouse, governance

| Area | Skill and guidance | What we do (evidence) | Verdict | Severity | Recommended fix |
| --- | --- | --- | --- | --- | --- |
| Metric view structure | metric-views Rule 1: one fact source with dimensions in `joins`; Rule 2: a base view only for multi-fact KPIs, pre-aggregated "to avoid fan-out". | YAML 1.1 views with measure comments. `hotel_property_kpis` joins pre-aggregated disputes and the property dimension inside a SQL `source` (`databricks/metric_views.sql:4-16`). | partial | low | Acceptable (pre-aggregated, multi-fact). Move the property dimension to a `joins` block where possible. |
| Metric view semantics | metric-views: Runtime 17.3+ adds semantic metadata (`synonyms`, `display_name`, `format`), which Genie uses. | None of the 6 views use them (`metric_views.sql`). | deviates | low | Add synonyms and display names, especially for the acronym measures (OCC, ADR, RevPAR, ALOS). |
| Dashboard datasets | aibi-dashboards: "Fewer datasets is better: one dataset backing as many widgets as possible", and "Queries must use bare table names only". | One dataset per widget, 19 in total, with fully qualified names (`databricks/build_dashboard.py:20,24-25`). Live: `dataset_catalog` and `dataset_schema` are null. | deviates | low | Use one dataset per domain and bare names with `--dataset-catalog` and `--dataset-schema`, so cross-filtering works and the dashboard ports between catalogs. |
| Dashboard layout and design | aibi-dashboards: every page needs `"layoutVersion": "GRID_V1"`; counters "height 3-4 (never 2)"; add a global date filter and set `uiSettings.theme`. | No `layoutVersion`, counters at height 2, no filters, no theme (`build_dashboard.py:61-64,91-97`; live). | deviates | low | Apply the skill's layout rules and add a date filter. |
| Dashboard publishing | aibi-dashboards: omit `--embed-credentials` "when queries must run as each viewer". | Live: published with `embed_credentials: false`. | follows | — | None. |
| Warehouse | dbsql: "Databricks recommends serverless SQL warehouses"; for "unpredictable spikes: set max_num_clusters high". | Serverless 2X-Small, 1 cluster, 5-minute auto-stop (`databricks/warehouse.json`). It serves Genie, the agent's SQL, the dashboard and evals. | partial | low | Allow 2 to 3 clusters so an eval or dashboard load doesn't queue guest turns. |
| UC constraints and tags | genie-agents uses declared keys as join evidence; unity-catalog covers tags and table properties. | PK, FK and NOT NULL constraints (`ontology.sql`); domain tags and certification tags (`deploy.py:34-61`). | follows | — | None. |
| Agent identity grants | unity-catalog: "Grant minimal access … at the narrowest securable that works." | Live: the agent service principal has only `USE CATALOG` and `SELECT`, `USE SCHEMA` on the two schemas. Secret scope ACL gives it `READ` only. | follows | — | None (the write path escapes this through the job's run-as; see above). |

### Delivery and platform choices

| Area | Skill and guidance | What we do (evidence) | Verdict | Severity | Recommended fix |
| --- | --- | --- | --- | --- | --- |
| Deployment as code | dabs: bundles manage "creating, configuring, validating, deploying" resources with targets and permissions. metric-views: "To source-control a metric view, commit its complete SQL definition and execute it through a bundle-managed SQL job." genie-agents CI/CD: reference the space in `databricks.yml` and store its JSON in version control. | No `databricks.yml`. Jobs, metric views, Genie, dashboard, warehouse and Vector Search are created by custom REST scripts (`databricks/deploy.py`, `workspace.py`, `build_knowledge.py`). `infra/hotel-databricks.bicep` creates only the workspace. | not implemented | medium | Move jobs, dashboard, metric-view SQL job and permissions into a bundle with dev and prod targets; keep Genie JSON alongside it. |
| Agent hosting | apps `agents.md`: the `agents()` plugin hosts a tool-calling agent, runs plugin tools "as the user (OBO)", and gates mutating tools on approval. | The agent runs on Model Serving via `agents.deploy` (`deploy_agent.py:37-45`); the README already notes Apps is the recommended path (`databricks/README.md:178-179`). | partial | low | Keep Model Serving for the Teams relay. Consider an App if per-user data access or built-in approvals become requirements. |
| No-code alternative | ml-training `genai-agents.md`: "Hand-roll a `ResponsesAgent` only when you need a custom orchestration Genie can't express." | A custom agent orchestrates Genie, Vector Search and a write job, with routing logic (`agent.py:226-243`). | follows | — | Justified: Genie Agents can't run the reservation write. |

## Recommended but not implemented

These are things the skills recommend that the build doesn't do at all:

- **Declarative Automation Bundles** for jobs, dashboards, metric views, Genie export and
  permissions.
- **Unity Gateway model services** (`system.ai.*`) instead of pay-per-token `databricks-*`
  endpoints, with rate limits and fallbacks.
- **Declared model resources** (`resources=[...]`) for passthrough auth, and **UC model
  aliases** for promotion and rollback.
- **Human-in-the-loop approval** for mutating tools, and on-behalf-of-user tool calls.
- **Production monitoring**: registered and started scorers on endpoint traces.
- **Review App labeling and judge alignment**.
- **UC trace storage** for the experiment.
- **Genie `column_configs`, sample questions and native benchmark evaluation**.
- **Databricks Apps** hosting (optional here; Model Serving is still supported).

## Method and limits

- Live inspection used only read commands (`serving-endpoints get` and `get-permissions`,
  `registered-models get`, `genie get-space`, `jobs get`, `get-permissions` and `list-runs`,
  `vector-search-indexes get-index`, `warehouses get`, `lakeview get`, `experiments get`,
  `secrets list-acls` and `grants get`). No SQL ran on the warehouse.
- Registered online scorers couldn't be listed through the CLI, so the monitoring finding is
  based on the repository only.
- The skills' text doesn't cover AI Gateway guardrail policies for custom agent endpoints, so
  guardrails aren't scored here beyond the rate-limit and usage-tracking points above.
