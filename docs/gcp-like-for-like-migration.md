# Hotel data estate on Google Cloud: like-for-like migration design

This is a design and estimate only. No Google Cloud account, project, billing account or resource
was created for it. It describes the Google Cloud services needed to reproduce the hotel Fabric
estate in this repository, and the Azure Databricks analog being built on the
`mcasalaina-databricks-migration` branch, as closely as Google Cloud allows.

Costs are in [gcp-cost-estimate.md](gcp-cost-estimate.md). The three-platform comparison is in
[fabric-databricks-gcp-comparison.md](fabric-databricks-gcp-comparison.md).

All Google sources were read on **2026-12-15**. Google renamed several products in 2026. This
document uses the current names and gives the old name once:

| Current name | Former name |
| --- | --- |
| Gemini Enterprise Agent Platform ("Agent Platform") | Vertex AI |
| Agent Runtime | Vertex AI Agent Engine (the API resource is still `ReasoningEngine`) |
| Knowledge Catalog | Dataplex Universal Catalog |
| Data Studio / Data Studio Pro | Looker Studio / Looker Studio Pro |
| Gemini Enterprise | Google Agentspace |
| Agent Search | Vertex AI Search |
| Google Cloud Serverless for Apache Spark (Managed Service for Apache Spark) | Dataproc Serverless |

Stage labels: **GA**, **Preview**, or **no label** when the cited page states no launch stage.
"No label" does not mean GA.

## 1. What has to be reproduced

| Fabric item (this repo) | What it contains | Databricks analog (sibling branch) |
| --- | --- | --- |
| `HotelOperations` lakehouse | 12 authoritative Delta tables: properties, room types, rooms, amenities, rates, daily inventory and metrics, outlets, rate plans, maintenance requests, work orders | `hotel_operations` schema |
| `HotelGuestServices` lakehouse | 16 Delta tables: guests, reservations, stays, folios, payments, disputes, special requests, audit and saga control tables, plus 7 `ops_` shortcuts | `hotel_guest_services` schema |
| `HotelOperationsModel` | Direct Lake semantic model, 9 tables, 21 DAX measures (OCC, ADR, RevPAR, ALOS, Room Revenue, Completed Stay Count, Cancellation Rate, No Show Rate, Disputes, Requests, Restaurant Covers and others) | Unity Catalog metric views |
| `HotelOperationsReport` | Two pages: Performance & bookings; Operations & service | AI/BI dashboard, two pages |
| `HotelOperationsAgent` | Published Fabric Data Agent over both lakehouses and the model: agent instructions, per-source instructions and descriptions, schema descriptions, 10–11 few-shots per SQL source, Topics, 7 isolation checks, MCP endpoint | Genie Agent with general instructions, example SQL, joins, benchmarks |
| `HotelOperationsOntology` | 10 entity types, 8 relationship types; graph model is empty | PK/FK constraints, Genie Ontology Pages and domains |
| 9 Spark notebooks | Initial load, deterministic reset, validation, 4 write actions (reservation, restaurant, billing dispute, service request) with optimistic concurrency and audit events, aggregate refresh, data agent publish | Serverless jobs |
| Hotel servicing agent | Foundry hosted agent using the data agent through a Foundry toolbox, Foundry IQ (Azure AI Search) over 95 hotel documents with property and date filters, Work IQ, Web IQ, Voice Live, Agent 365 / Teams | Not in scope of the Databricks branch |

Data volume, measured by running `scripts/generate_hotel_data.py --scale full` locally on
2026-12-15: 20 properties, 2,300 rooms, 25,000 guests, 268,906 reservations, 254,884 stays,
254,884 folios, 778,719 folio transactions, 35,000 restaurant reservations, 37,808 special
requests, 11,153 maintenance requests, 2,005 disputes and 31,680 daily inventory and rate rows.
That is **2,008,297 CSV rows in 23 files, 167 MB**, plus 95 Markdown documents (380 KB). The
`SCALE_COUNTS` table in the generator lists smaller base counts (for example 75,000
reservations); the realistic-data pass adds rows on top of them. Sizing in this document uses the
measured output.

## 2. Target architecture

**Region:** `us-east4` (Northern Virginia), the Google region closest to Azure East US 2 (also
Virginia). `us-east1` (South Carolina) is the alternative; its storage and Spark prices are
slightly lower. Note that `fabric/topology.json` records the Fabric capacity region as Central US.
Conversational Analytics data agents are created in `US`, `EU` or `global` and the region cannot be
changed after saving ([create data agents](https://docs.cloud.google.com/bigquery/docs/create-data-agents)).
Check during build whether an agent in `US` can use a `us-east4` dataset; if it cannot, put the
dataset in the `US` multi-region. Neither choice changes the estimate.

| Layer | Google Cloud service | Replaces |
| --- | --- | --- |
| Landing | Cloud Storage bucket `hotel-landing` (CSV and the 95 documents) | OneLake Files |
| Tables | BigQuery datasets `hotel_operations` and `hotel_guest_services`, native tables. Seven authorized views in `hotel_guest_services` replace the `ops_` shortcuts | Lakehouse Delta tables, shortcuts |
| Transforms | Dataform (BigQuery pipelines) with assertions, scheduled | Aggregate refresh notebook |
| Notebooks | BigQuery Studio notebooks (Colab Enterprise runtime); Serverless for Apache Spark only if PySpark is kept as-is | Fabric notebooks |
| Write actions | Four Cloud Run functions running BigQuery multi-statement transactions | Four action notebooks |
| Semantic layer | Option A: BigQuery views plus data-agent verified queries. Option B: Looker (Google Cloud core) LookML model | `HotelOperationsModel` |
| Report | Option A: Data Studio (free; enough for the two-page report). Option B: Looker dashboards | `HotelOperationsReport` |
| Data agent | Conversational Analytics data agent in BigQuery Studio, published to Gemini Enterprise and exposed through the managed Conversational Analytics MCP endpoint | `HotelOperationsAgent` |
| Ontology and graph | BigQuery Graph property graph over the 10 entity tables; Knowledge Catalog glossary, aspects and entry links | `HotelOperationsOntology` and graph model |
| Catalog and governance | Knowledge Catalog (lineage, data quality, profiling, glossary); BigQuery row access policies, policy tags, data masking | OneLake security, Fabric lineage, Purview |
| Forecasting | BigQuery ML `ARIMA_PLUS`; `AI.FORECAST` (TimesFM 2.5) as a zero-shot comparator | Fabric AutoML |
| Agent | ADK agent on Agent Runtime with Gemini 4 Hydrogen (GA), or keep the Foundry agent and call Google through MCP | Foundry hosted agent |
| Documents | Agent Search data store with metadata filters (or RAG Engine) | Foundry IQ / Azure AI Search |
| Enterprise assistant | Gemini Enterprise with the Microsoft 365 connector | Microsoft 365 Copilot, Work IQ |
| Web grounding / voice | Grounding with Google Search; Gemini Live API on Agent Runtime or Cloud Run | Web IQ; Voice Live |
| Identity | Workforce Identity Federation with Microsoft Entra ID; Workload Identity Federation from Azure managed identities | Entra ID |
| Orchestration | Cloud Scheduler, Workflows | Fabric schedules, pipelines |

## 3. Data movement from Azure and OneLake

| Option | What the docs say | Stage | Fit |
| --- | --- | --- | --- |
| Regenerate with the deterministic generator and load into BigQuery | Same seed gives byte-identical CSVs; BigQuery load jobs from Cloud Storage | GA | **Recommended.** Matches the Databricks branch, which also does not copy from OneLake. Live Fabric action rows written by the mutation notebooks are not in the raw files. |
| Storage Transfer Service from Azure | Agentless transfers from Azure Blob Storage with SAS, shared key or federated auth. No Google service charge ([STS Azure source](https://docs.cloud.google.com/storage-transfer/docs/source-microsoft-azure), [pricing](https://cloud.google.com/storage-transfer/pricing)) | No label | OneLake's ADLS-compatible endpoint is **not** documented as a source. Export the Delta or CSV files to an ADLS Gen2 / Blob account first. |
| BigQuery Data Transfer Service for Azure Blob / ADLS | SAS token, recurring transfers at least one hour apart; listed as a no-charge connector ([blob transfer](https://docs.cloud.google.com/bigquery/docs/blob-storage-transfer)) | No label | Same OneLake caveat. Useful for a nightly feed. |
| BigQuery Omni on Azure | External tables over Azure Blob, including Delta Lake; cross-cloud joins with a 60 GB per-transfer limit; materialized-view replicas. Enterprise edition only ([Omni](https://docs.cloud.google.com/bigquery/docs/omni-introduction), [Azure tables](https://docs.cloud.google.com/bigquery/docs/omni-azure-create-external-table)) | No label; Azure Iceberg option Preview | Avoids a copy, but needs an Enterprise reservation in the Azure region ($0.087/slot-hour) and still cannot read OneLake directly. Not used in the estimate. |

## 4. Feature matrix

Keys, as in [genie-vs-fabric-data-agent-comparison.md](https://github.com/mcasalaina/hotel-agent-a365/blob/mcasalaina-databricks-migration/docs/genie-vs-fabric-data-agent-comparison.md):
**Equivalent** (does the same job), **Partial** (covers the need differently or in part),
**None** (no documented equivalent). The match is GCP against Fabric; the Databricks column says
where Databricks differs.

### 4.1 Data platform

| Fabric feature | GCP equivalent | Stage | Match | Databricks note | Source |
| --- | --- | --- | --- | --- | --- |
| Lakehouse Delta tables | BigQuery native tables. BigQuery-managed Iceberg tables if an open format is required; BigLake Delta external tables are read-only from BigQuery | No label | Equivalent | Same (Delta in Unity Catalog) | [Iceberg](https://docs.cloud.google.com/bigquery/docs/biglake-iceberg-tables-in-bigquery), [Delta](https://docs.cloud.google.com/bigquery/docs/create-delta-lake-table) |
| Shortcuts between lakehouses | Authorized views or direct cross-dataset queries | GA | Partial | Same catalog, no shortcut needed | [Authorized views](https://docs.cloud.google.com/bigquery/docs/authorized-views) |
| PK/FK relationships | Unenforced primary and foreign keys; used for join optimization | No label | Equivalent | Same (informational constraints) | [Keys](https://docs.cloud.google.com/bigquery/docs/primary-foreign-keys) |
| Spark notebooks | BigQuery Studio notebooks on Colab Enterprise; Serverless for Apache Spark for PySpark | No label | Equivalent | Same | [Spark](https://docs.cloud.google.com/managed-spark/docs/concepts/serverless-spark-compare), [notebook schedules](https://docs.cloud.google.com/bigquery/docs/orchestrate-notebooks) |
| Write actions with optimistic concurrency and audit | Multi-statement transactions, snapshot isolation, `MERGE`. Mutating transactions contend at **table** level and conflicting ones fail | No label | Partial | Delta row-level conflict detection | [Transactions](https://docs.cloud.google.com/bigquery/docs/transactions) |
| Declarative transforms and quality rules | Dataform / BigQuery pipelines with assertions. Assertions flag rows; dropping rows must be written in SQL | GA (pipelines) | Partial | Lakeflow expectations (`expect_or_drop`) | [Dataform](https://cloud.google.com/dataform/pricing) |
| AI-assisted data engineering | Data Engineering Agent writes Dataform code; it cannot run or schedule pipelines | GA (Apr 2026) | Partial | Genie Code | [DEA overview](https://docs.cloud.google.com/gemini/data-agents/data-engineering-agent/agent-overview) |
| Notebook assistant | Data Science Agent in Colab Enterprise ("Accept & run") | GA (May 2026) | Equivalent | Genie Code | [Data Science Agent](https://docs.cloud.google.com/bigquery/docs/colab-data-science-agent) |
| Forecasting (AutoML) | BigQuery ML `ARIMA_PLUS`; `AI.FORECAST` with TimesFM 2.5 (default) or 3.0 | ARIMA_PLUS GA; TimesFM 2.5 no label; 3.0 Preview | Equivalent | AutoML serverless forecasting ([Public Preview](https://learn.microsoft.com/azure/databricks/machine-learning/train-model/serverless-forecasting)) | [AI.FORECAST](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/bigqueryml-syntax-ai-forecast) |
| Row-level security | Row access policies (on-demand, Enterprise, Enterprise Plus; **not Standard edition**) | No label | Equivalent | ABAC row filters | [RLS](https://docs.cloud.google.com/bigquery/docs/row-level-security-intro), [editions](https://docs.cloud.google.com/bigquery/docs/editions-intro) |
| Column-level security | Policy tags (hide) and dynamic data masking (mask) | No label | Equivalent | Column masks | [CLS](https://docs.cloud.google.com/bigquery/docs/column-level-security-intro), [masking](https://docs.cloud.google.com/bigquery/docs/column-data-masking-intro) |
| Lineage | Knowledge Catalog lineage, table and supported column level, 30-day retention, appears 30 minutes to 24 hours after a job; load jobs get table level only | Supported column lineage GA | Partial (better than Fabric on columns, slower to appear) | Column lineage GA | [Lineage](https://docs.cloud.google.com/knowledge-catalog/docs/about-data-lineage), [limits](https://docs.cloud.google.com/knowledge-catalog/docs/troubleshooting-lineage) |
| Data quality and profiling | Knowledge Catalog data quality and profile scans | No label | Equivalent | Lakehouse monitoring | [Profiling](https://docs.cloud.google.com/knowledge-catalog/docs/quickstart-data-profile) |

### 4.2 Semantic layer and report

| Fabric feature | GCP equivalent | Stage | Match | Databricks note | Source |
| --- | --- | --- | --- | --- | --- |
| Direct Lake semantic model with DAX measures | Looker LookML (dimensions, measures, explores, joins). Without Looker: BigQuery views and verified queries. DAX must be rewritten either way | No label | Partial | Metric views | [Open SQL Interface](https://docs.cloud.google.com/looker/docs/sql-interface) |
| Semantic model consumed by other tools | Looker Open SQL Interface (JDBC, SELECT only); Knowledge Catalog ingests LookML, BigQuery Graph measures and Databricks metric views as agent context | Ingestion GA; Knowledge Studio Preview | Partial | Metric views are SQL objects | [Semantic model support](https://cloud.google.com/blog/products/data-analytics/expanded-semantic-model-support-in-knowledge-catalog) |
| Power BI report | Data Studio (free) or Data Studio Pro; or Looker dashboards | No label | Equivalent | AI/BI dashboard | [Data Studio Pro](https://docs.cloud.google.com/data-studio/about-pro) |
| Per-viewer security in the report | Data Studio "viewer's credentials". Workforce Identity Federation lists Data Studio as **unsupported**, so viewers need Google identities | No label | Partial | Publish with individual data permissions | [Credentials](https://docs.cloud.google.com/data-studio/data-credentials-article), [WIF services](https://docs.cloud.google.com/iam/docs/federated-identity-supported-services) |

### 4.3 Data agent (one row per item in the Genie-vs-Fabric comparison)

| Fabric Data Agent feature | GCP equivalent (Conversational Analytics data agent) | Stage | Match | Databricks note | Source |
| --- | --- | --- | --- | --- | --- |
| Data sources | Up to 100 knowledge sources (tables, views, graphs, UDFs) in BigQuery; Google suggests splitting above 20. Looker source: up to 5 Explores from one instance, one Explore per query | Conversational Analytics in BigQuery GA | Partial | 50 tables per Genie Agent | [Capabilities](https://docs.cloud.google.com/bigquery/docs/conversational-analytics), [Looker source](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/connect-looker) |
| Query languages (T-SQL, DAX, KQL, GQL) | GoogleSQL and GQL (graph sources), or LookML queries. No DAX | GA | Partial | SQL only | same |
| Source routing | One engine; the agent chooses among tables and graphs. Multi-agent routing via A2A | A2A Preview | Partial | Subagents (Beta) | [A2A](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/orchestrate-agents-a2a) |
| Agent-wide instructions | System instructions | GA | Equivalent | Equivalent | [Create agents](https://docs.cloud.google.com/bigquery/docs/create-data-agents) |
| Per-source instructions | None. Put guidance in table and field descriptions and in system instructions | — | None | None | same |
| Source descriptions for routing | Table descriptions | GA | Partial | Partial | same |
| Table and column descriptions | Table and field descriptions in the agent, plus BigQuery and Knowledge Catalog metadata | GA | Equivalent | Equivalent | same |
| Synonyms | Field synonyms and glossary terms | GA | Equivalent (Fabric has synonyms only in the model and ontology) | Equivalent | same |
| Value matching and spelling | No documented equivalent of Genie entity matching found | — | None | Genie only | — |
| Topics (large, relevance-retrieved guidance) | None documented. Closest: glossary terms, Knowledge Catalog context sets (Knowledge Studio, Preview) | Preview | Partial | Pages (closest) | [Semantic model support](https://cloud.google.com/blog/products/data-analytics/expanded-semantic-model-support-in-knowledge-catalog) |
| Example queries (few-shots) | Verified queries, static or parameterized | GA | Equivalent | Equivalent | [Create agents](https://docs.cloud.google.com/bigquery/docs/create-data-agents) |
| Verified answers | A matching verified query runs as written, which is the same idea as Genie trusted assets | GA | Equivalent (stronger than Fabric data agent) | Equivalent | same |
| Governed metrics | Looker measures, or SQL views; BigQuery Graph measures for graph aggregation (not a DAX replacement) | No label | Partial | Metric views | [Graph measures](https://docs.cloud.google.com/bigquery/docs/graph-measures) |
| Join relationships | Unenforced PK/FK, LookML joins, graph edges | No label | Equivalent | Equivalent | [Keys](https://docs.cloud.google.com/bigquery/docs/primary-foreign-keys) |
| Write operations | Agents cannot run DML | GA | Equivalent (Fabric agent is read-only too) | Equivalent | [Capabilities](https://docs.cloud.google.com/bigquery/docs/conversational-analytics) |
| Evaluation | No dedicated data-agent benchmark tool found. Use Agent Evaluation (test cases, traces, online monitors) or the repo's 7 isolation checks over the API or MCP | Evaluation no label; sandbox evaluation Preview | Partial | Benchmarks (500 questions) | [Evaluate agents](https://docs.cloud.google.com/gemini/platform/optimize/evaluation/evaluate-agents) |
| Monitoring and feedback | Agent observability (adoption, latency, cost); optional conversation logging to BigQuery. Turns are **not** logged when sources use row policies, policy tags or masking. Looker feedback review | Observability GA (Nov 2, 2026); logging GA (Nov 17, 2026); Looker feedback Preview | Partial | Monitor tab | [API release notes](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/release-notes), [logging overview](https://docs.cloud.google.com/bigquery/docs/conversation-logging-overview) |
| Draft and published lifecycle | Draft agents cannot be shared; published agents are shared with user, viewer or editor roles | No label | Equivalent | Partial | [Create agents](https://docs.cloud.google.com/bigquery/docs/create-data-agents) |
| Programmatic Q&A | Conversational Analytics API; managed MCP endpoint `geminidataanalytics.googleapis.com/mcp` (BigQuery: end-user 3-legged OAuth; Looker: also Looker API credentials) | API GA; MCP GA (Nov 12, 2026) | Equivalent | Equivalent | [Connect MCP](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/connect-mcp) |
| Generic SQL MCP | BigQuery MCP server (metadata and SQL, read-only SQL tool has no GQL, 3,000-row cap); MCP Toolbox for Databases (open source, self-hosted) | No label | n/a | DBSQL MCP | [BigQuery MCP](https://docs.cloud.google.com/bigquery/docs/use-bigquery-mcp), [Toolbox](https://docs.cloud.google.com/bigquery/docs/pre-built-tools-with-mcp-toolbox) |
| Foundry integration | Foundry agent calls the managed MCP endpoint with Google OAuth. Not tested; Foundry would need to complete Google's OAuth flow per user | Inference | Partial | Partial | — |
| Microsoft 365, Teams, Copilot Studio | No documented Teams app or Copilot plugin for Gemini Enterprise or data agents. Gemini Enterprise has Microsoft 365 and Teams **connectors** that read from and act on Microsoft 365 | Connectors no label | None (for publishing into Teams) | Equivalent (plugin, Teams app) | [M365 connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/ms-365), [Teams connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/ms-teams) |
| Publishing to an enterprise assistant | Publish to Gemini Enterprise; this requires custom-agent registration and Agent Gateway permissions. Registering externally hosted A2A agents is Preview | Publishing: no label; A2A: Preview | Equivalent | Genie in M365 Copilot | [Create agents](https://docs.cloud.google.com/bigquery/docs/create-data-agents) |
| Data security | Queries run with the chatting user's BigQuery permissions; RLS, CLS and masking apply | No label | Equivalent | Equivalent | same |
| Unstructured data | Not in the data agent. Use Agent Search or RAG Engine in the custom agent | — | Partial | Partial | — |
| Limits | 100 sources, 1.9 MB stored context per agent, 30 chat requests per minute per project | Quota page Preview banner | n/a | n/a | [Quotas](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/quotas) |
| Pricing | Data Cloud agent tokens: $3 per million input, $20 per million output. Free trial through **2026-12-31** | — | n/a | Genie free for users through 2027-01-31 | [Data agents pricing](https://cloud.google.com/products/data-agents/pricing) |

### 4.4 Ontology and graph

| Fabric feature | GCP equivalent | Stage | Match | Databricks note | Source |
| --- | --- | --- | --- | --- | --- |
| Entity types bound to tables (10) | BigQuery Graph node tables over the same tables or views | Data-agent graph connection GA | Equivalent | Tables plus comments | [Graph overview](https://docs.cloud.google.com/bigquery/docs/graph-overview) |
| Relationship types (8) | Graph edge definitions on the key columns | same | Equivalent | PK/FK | same |
| Graph model with GQL | ISO GQL-compatible queries over the property graph; honors row and column controls. Fabric's graph is empty in this tenant, so GCP would demonstrate graph traversal where Fabric currently does not | No label | Equivalent | None | same |
| Ontology as agent context | Data agents can use graphs as knowledge sources. **Doc conflict:** the graph overview says GQL can run on-demand; the Conversational Analytics page says agent-generated GQL needs an Enterprise or Enterprise Plus reservation | GA | Equivalent, pending the edition check | Genie Ontology | [Graph overview](https://docs.cloud.google.com/bigquery/docs/graph-overview), [CA graphs](https://docs.cloud.google.com/bigquery/docs/conversational-analytics#graphs) |
| Business glossary and domains | Knowledge Catalog glossaries, terms, aspects; entry links relate **metadata** entries, not records | Entry links GA | Equivalent | Pages, domains | [Glossaries](https://docs.cloud.google.com/knowledge-catalog/docs/manage-glossaries), [entry links](https://docs.cloud.google.com/knowledge-catalog/docs/entries-relationship) |
| Learned context from usage | Not documented | — | None | Genie Ontology learned knowledge | — |

### 4.5 Agent and application layer

| Azure item | GCP equivalent | Stage | Match | Source |
| --- | --- | --- | --- | --- |
| Foundry hosted agent (Python) | ADK agent on Agent Runtime (or Cloud Run / GKE); Agent Sessions and Memory Bank | No label | Equivalent | [ADK](https://docs.cloud.google.com/gemini/platform/build/adk) |
| Foundry toolbox (MCP) | ADK `MCPToolset`; MCP Toolbox for Databases; Agent Gateway and Agent Registry for governance | No label | Partial | [Toolbox](https://docs.cloud.google.com/bigquery/docs/pre-built-tools-with-mcp-toolbox) |
| Foundry IQ (filtered knowledge retrieval) | Agent Search data store with metadata filters, or RAG Engine metadata search (`v1beta1`). The repo requires enforced property and validity-window filters; both must be tested for enforcement, not just ranking | RAG metadata search Preview | Partial | [RAG metadata search](https://docs.cloud.google.com/gemini/platform/build/rag-engine/use-metadata-search) |
| Work IQ (read and mail actions) | Gemini Enterprise Microsoft 365 connector (SharePoint, OneDrive, Outlook, Teams via Graph) with actions | No label | Partial | [M365 connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/ms-365) |
| Web IQ (weather only in this repo) | Google Maps Platform Weather API behind a governed weather tool; Grounding with Google Search for general web questions | No label | Equivalent | [Maps pricing](https://developers.google.com/maps/billing-and-pricing/pricing), [Grounding](https://docs.cloud.google.com/gemini/platform/models/tools/grounding/grounding-with-google-search) |
| Voice Live | Gemini Live API (bidirectional audio, interruption, function calling) | No label | Equivalent | [Live API](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/live-api) |
| Agent 365 agent identity (Entra agent ID, blueprint) | Agent Identity on Agent Runtime: a SPIFFE-based IAM principal per agent, granted its own IAM roles; Agent Registry and Agent Gateway for discovery and policy; published to Gemini Enterprise | Registry GA; Identity stage not stated | Equivalent | [Agent identity](https://docs.cloud.google.com/gemini/platform/scale/runtime/agent-identity), [Agent Registry](https://docs.cloud.google.com/agent-registry/pricing) |
| Agent user's mailbox and Teams presence | A Google Workspace account for the agent (Gmail, Google Chat app). Gemini Enterprise's Outlook, Teams and Google Chat connectors act with the authorizing user's delegated permissions, not as the agent, so they do not replace the agent's own mailbox | Chat connector Preview | Partial | [Chat connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/gchat), [Outlook connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/ms-outlook) |
| Agent 365 / Teams channel, Bot Service, `/api/messages` bridge | Gemini Enterprise as the user surface; it calls Agent Runtime directly, so no always-on bridge. No documented Teams app | — | None | [Teams connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/ms-teams) |
| Content safety on the model deployment | Model Armor (prompt and response screening) | GA | Equivalent | [Model Armor](https://cloud.google.com/security/products/model-armor) |
| Container Apps, Container Registry, Key Vault | Cloud Run services and jobs, Artifact Registry, Secret Manager | GA | Equivalent | [Cloud Run](https://cloud.google.com/run/pricing) |
| VNet, private endpoint, private DNS | Private Service Connect, Cloud DNS, Direct VPC egress, Cloud NAT | GA | Equivalent | [VPC pricing](https://cloud.google.com/vpc/network-pricing) |
| Foundry evaluations, ASSERT | Agent Evaluation (prebuilt metrics, custom LLM-judge metrics, online monitors), Gen AI evaluation service | No label; sandbox evaluation Preview | Equivalent | [Evaluate agents](https://docs.cloud.google.com/gemini/platform/optimize/evaluation/evaluate-agents) |
| Tracing (App Insights) | Agent observability with OpenTelemetry traces, Cloud Logging, Cloud Trace | No label | Equivalent | [Observability](https://docs.cloud.google.com/gemini/platform/optimize/observability) |
| Entra ID users | Workforce Identity Federation (OIDC or SAML) with Entra. GA for BigQuery and Looker; Data Studio unsupported; federated users cannot save queries in the federated console | GA | Partial | [WIF services](https://docs.cloud.google.com/iam/docs/federated-identity-supported-services) |
| Managed identity to Google APIs | Workload Identity Federation from Azure | No label | Equivalent | [Other clouds](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds) |

## 5. Notebook-by-notebook port

| Fabric notebook | GCP implementation |
| --- | --- |
| `HotelInitialLoad` | BigQuery load jobs from `gs://hotel-landing/*.csv` with explicit schemas; refuse to overwrite non-empty tables, as the Fabric and Databricks loaders do |
| `HotelAuthoritativeReset` | SQL script that recreates tables from the landing files, or restores from table snapshots taken after the initial load |
| `HotelValidation` | Dataform assertions for counts, keys and required business fixtures, plus a Knowledge Catalog data quality scan |
| `HotelReservationAction`, `HotelRestaurantAction`, `HotelBillingDisputeAction`, `HotelServiceRequestAction` | Cloud Run functions. Each runs `BEGIN TRANSACTION ... COMMIT` with a version predicate in the `UPDATE`/`MERGE`, checks affected rows, writes the audit event in the same transaction, and retries on transaction conflict. Because BigQuery serializes mutating transactions per table, load-test concurrent actions |
| `HotelAggregateRefresh` | Dataform workflow scheduled nightly; includes the occupancy forecast retrain (`CREATE MODEL ... ARIMA_PLUS`, `ML.FORECAST`) |
| `HotelDataAgentRuntimePublish` | Script that updates the data agent through the Conversational Analytics API, publishes it, then runs the 7 isolation checks from `fabric/data-agent/draft/quality-gates.json` against the MCP endpoint |

## 6. Gaps to state plainly

1. **No Microsoft 365 or Teams publishing.** Fabric and Databricks both reach Copilot and Teams.
   Google reaches into Microsoft 365 through connectors, but users chat in Gemini Enterprise.
2. **No per-source instructions or Topics.** Same gap as Genie.
3. **No DAX.** All 21 measures must be rewritten in LookML or SQL and reconciled against
   `HotelOperationsModel` (OCC 73.26%, Completed Stay Count 117,539, Room Revenue about $2.79bn).
4. **Identity.** Entra federation works for BigQuery and Looker but not Data Studio, and the
   Foundry-to-Google MCP path needs per-user Google OAuth. Test users need Google identities or
   federation, which the Microsoft paths avoid.
5. **OneLake is not a documented transfer source.** Regenerate or export to Blob first.
6. **Write concurrency.** BigQuery transactions conflict at table level, unlike Delta's file-level
   optimistic concurrency.
7. **Conversation logs skip governed sources.** With RLS or masking on, data agent turns are not
   logged, so tracing relies on BigQuery job history and audit logs.
8. **The agent's own identity splits in two.** Agent Identity gives the agent its own IAM principal
   for Google resources. But Gemini Enterprise's Microsoft 365 and Google Chat connectors act as
   the signed-in user. For the agent to send mail and chat as itself, as the Agent 365 agent user
   does, it needs its own Workspace account, and its Teams presence has no Google equivalent.
9. **Where GCP is ahead:** a queryable property graph usable by the data agent (Fabric's graph is
   empty here; Databricks has none), verified queries that run as written, column-level lineage,
   and GA SQL forecasting.

## Sources

All accessed 2026-12-15.

- BigQuery: [pricing](https://cloud.google.com/bigquery/pricing), [editions](https://docs.cloud.google.com/bigquery/docs/editions-intro), [external tables](https://docs.cloud.google.com/bigquery/docs/external-tables), [transactions](https://docs.cloud.google.com/bigquery/docs/transactions), [graph overview](https://docs.cloud.google.com/bigquery/docs/graph-overview), [graph measures](https://docs.cloud.google.com/bigquery/docs/graph-measures), [MCP](https://docs.cloud.google.com/bigquery/docs/use-bigquery-mcp)
- Conversational Analytics: [overview](https://docs.cloud.google.com/bigquery/docs/conversational-analytics), [create agents](https://docs.cloud.google.com/bigquery/docs/create-data-agents), [GA announcement](https://cloud.google.com/blog/products/data-analytics/conversational-analytics-in-bigquery-now-ga), [API release notes](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/release-notes), [quotas](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/quotas), [integration patterns](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/integration-patterns)
- Knowledge Catalog: [lineage](https://docs.cloud.google.com/knowledge-catalog/docs/about-data-lineage), [aspects](https://docs.cloud.google.com/knowledge-catalog/docs/about-aspects), [release notes](https://docs.cloud.google.com/knowledge-catalog/docs/release-notes), [pricing](https://cloud.google.com/products/knowledge-catalog/pricing)
- Looker and Data Studio: [Looker pricing](https://cloud.google.com/looker/pricing), [Looker conversational analytics](https://docs.cloud.google.com/looker/docs/conversational-analytics-overview), [Data Studio](https://docs.cloud.google.com/data-studio/welcome)
- Agent Platform and Gemini Enterprise: [editions](https://docs.cloud.google.com/gemini/enterprise/docs/editions), [product comparison](https://docs.cloud.google.com/gemini/enterprise/docs/choose-product), [A2A registration](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-a2a-agent), [Gemini for business](https://cloud.google.com/gemini)
- Identity: [Workforce Identity Federation supported services](https://docs.cloud.google.com/iam/docs/federated-identity-supported-services)
- Transfers: [Storage Transfer Service, Azure](https://docs.cloud.google.com/storage-transfer/docs/source-microsoft-azure), [BigQuery DTS, Blob](https://docs.cloud.google.com/bigquery/docs/blob-storage-transfer), [Omni](https://docs.cloud.google.com/bigquery/docs/omni-introduction)
