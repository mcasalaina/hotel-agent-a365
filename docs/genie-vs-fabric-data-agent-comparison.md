# Databricks Genie vs. Fabric Data Agent: feature and context comparison

This document compares the hotel **Fabric Data Agent** (`HotelOperationsAgent`) with its Azure
Databricks analog built on a **Genie Agent** (formerly Genie Space). It covers the agents and the context
each one draws on: ontology, semantic layer, instructions, examples and metadata.

Status keys used in the tables:

- **Equivalent**: both products have a feature that does the same job.
- **Partial**: the other product covers the same need in a different way, or covers part of it.
- **None**: no documented equivalent.

The **Verified here** column separates what was configured and tested in this tenant from what is only
documented. "Fabric: verified" means it was observed on the live `Hotel` workspace
(`f60e994a-5997-48c2-8a94-3e349ffcba5c`) on 2026-12-14. Genie entries were observed on the live
`hotel-databricks-eastus2` workspace on 2026-12-15.

Sources are the Microsoft Learn pages linked at the end, read on 2026-12-15. Both products change often,
so recheck preview features before a demo.

Tenant status: the Databricks estate is live. Data, metric views, dashboard,
domains, certification and the Genie Agent are deployed and verified. See the
[Databricks runbook](../databricks/README.md).

## 1. Short answer to the two example questions

| Question | Fabric Data Agent | Genie Agent | Match |
| --- | --- | --- | --- |
| Does it have example queries? | Yes. Per data source, natural-language question plus SQL, KQL, DAX or GQL. The agent retrieves the closest examples by vector similarity. Query templates with parameters are preview-runtime only. | Yes. **Example SQL queries**, static or parameterized, each with optional **usage guidance**. A parameterized example used verbatim returns a **verified answer** (a "trusted asset"). Unity Catalog **SQL functions** can also be trusted assets. | **Equivalent**, and Genie adds the verified-answer badge and SQL functions. |
| Does it have data source instructions? | Yes. A separate instruction block per data source, sent whenever the agent queries that source. | **No per-source instruction field.** A Genie Agent queries one SQL engine over up to 50 tables, so its guidance is split across general text instructions, agent-level table and column descriptions, synonyms, join relationships, SQL expressions with their own instructions, and usage guidance on examples. | **Partial.** Port Fabric per-source text into those Genie objects. |

## 2. Agent feature matrix

| Area | Fabric Data Agent | Genie Agent | Match | Verified here |
| --- | --- | --- | --- | --- |
| Data sources | Up to 5 sources: lakehouse, warehouse, SQL database, mirrored database, KQL database, semantic model, Graph model (preview), Ontology (preview), Azure AI Search (preview). | Up to 50 Unity Catalog tables, views or metric views in one agent. MCP connections can be attached for Agent mode. Up to 50 other Genie Agents can be attached as **subagents** (Beta). | Partial | Fabric: verified, 3 published sources (two lakehouses and `HotelOperationsModel`). Genie: verified, 25 Unity Catalog tables and metric views |
| Query languages | T-SQL, DAX, KQL, GQL, chosen per source. | Databricks SQL only. | Partial | Fabric: verified (T-SQL and DAX answers). Genie: verified, Databricks SQL including `MEASURE()` on metric views |
| Source routing | Agent picks a source using agent instructions, data source descriptions, schema and examples. | No routing between engines. Genie chooses among tables in one catalog. Subagents give a parent/child routing pattern (Beta). | Partial | Fabric: verified (isolation checks hit the intended source). Genie: verified, isolation checks answered from the intended schema or metric view |
| Schema scoping | **Schema selection**: tables, views and functions per source. | Choose tables, views and metric views. **Hide columns** per agent without changing Unity Catalog. | Equivalent | Fabric: verified. Genie: verified, 25 curated objects (no staging or test schemas) |
| Agent-wide instructions | **Data agent instructions**, with a recommended objective / sources / terminology / response format. | **General instructions** text block. It counts as one of 100 instructions. | Equivalent | Fabric: verified (`fabric/data-agent/draft/Files/Config/draft/stage_config.json`). Genie: verified, Fabric instructions, acronym glossary and 2026-11-08 boundary rules |
| Per-source instructions | **Data source instructions**. | No per-source field. Use table descriptions, SQL expression instructions, example usage guidance and general instructions. | Partial | Fabric: verified (`datasource.json` per source). Genie: verified, ported into table descriptions and general instructions |
| Source description for routing | **Data source description**. | Table descriptions (agent-level overrides of Unity Catalog comments). No source-level description. | Partial | Fabric: verified. Genie: verified, per-table descriptions |
| Table and column descriptions | **Schema object descriptions** for SQL sources. Semantic models use their own metadata. | Unity Catalog comments by default, overridable per agent. Column descriptions. | Equivalent | Fabric: configured in `fabric/data-agent/schema-descriptions.json`. Genie: verified, Unity Catalog table and column comments from `schema-descriptions.json` |
| Synonyms | In the semantic model (Prep data for AI and linguistic metadata) and in the Ontology. No synonym field for SQL sources is described in the context docs. | Column synonyms and SQL expression synonyms in the knowledge store. | Partial | Fabric: not configured. Genie: not configured |
| Value matching and spelling | No documented equivalent in the context docs reviewed. | **Prompt matching**: format assistance (sample values) and **entity matching** (up to 120 string columns, up to 1,024 values each). | None (Genie only) | Genie: not configured |
| Large topic-scoped guidance | **Topics**: up to 1 million characters, retrieved by relevance and sent only for matching questions. SQL sources on NL2SQL only. | No exact equivalent. The closest options are Genie Ontology **Pages** (domain definitions retrieved as context) and scoped table, expression and example guidance. | Partial | Fabric: authored in `fabric/data-agent/topics/`. Native Topics readback is still unverified per `fabric/data-agent/README.md`. Genie: n/a (Topics content folded into general instructions) |
| Example queries | Static examples per source. Query templates are preview. Semantic-model DAX examples are preview. | Static and parameterized example SQL, with usage guidance. | Equivalent | Fabric: SQL few-shots configured (10–11 per source). The repo README says the runtime rejected native semantic-model few-shots, so the DAX examples live in instructions. Genie: verified, all 42 Fabric few-shots ported (DAX and GQL translated to SQL) |
| Verified or certified answers | Semantic model **verified answers** (Prep data for AI). They are not imported into data-agent source configuration. | **Trusted assets**: a parameterized example used verbatim, or a Unity Catalog SQL function, marked as a verified answer. | Partial | Fabric: not used. Genie: not configured (isolation checks kept as benchmarks only) |
| Reusable logic | Semantic model measures in DAX. SQL views and functions can be selected for SQL sources. | Knowledge store **SQL expressions** (measures, filters, fields), **metric views**, Unity Catalog SQL functions. | Equivalent | Fabric: verified (`HotelOperationsModel` measures). Genie: verified, 6 metric views |
| Join relationships | Text in data source instructions. Semantic model relationships. Ontology relationships when the ontology is mounted. | Knowledge store **join relationships** with cardinality. Unity Catalog primary and foreign keys are saved as joins automatically. | Equivalent | Fabric: joins described in instructions. Ontology not mounted. Genie: verified, 8 join specs plus informational PK/FK constraints (`databricks/ontology.sql`) |
| AI-assisted authoring | **Build agent with AI**, plus the context-authoring skill in `skills-for-fabric`. | **Genie Code** suggests descriptions and examples at creation time. **Knowledge mining** suggests expressions and joins from thumbs-up responses and downloads. | Equivalent | Not used in either. |
| Multi-step reasoning | Agent orchestrates calls across sources, shown in run steps. | **Agent mode** (default) does multi-step reasoning and returns a report with citations. Chat mode for direct Q&A. | Partial | Fabric: verified. Genie: Chat mode verified; Agent mode not tested |
| Explainability | Run steps show the chosen source, generated query and errors. MCP responses include a result CSV and a deep link. | Editors can see the generated SQL. Agent mode cites sources. | Equivalent | Fabric: verified (result CSV and deep link returned over MCP). Genie: verified, generated SQL and query results returned by the Conversation API |
| Evaluation | `fabric-data-agent-sdk` `evaluate_data_agent` with ground-truth questions, an optional critic prompt, and a sandbox or production stage. | **Benchmarks**: up to 500 questions per agent with LLM-judge scoring, run history, and Genie Code analysis of a run. | Equivalent | Fabric: the repo's 7 isolation checks plus one traversal question all passed over MCP on 2026-12-14. Genie: 7 benchmarks configured; isolation checks run through the Conversation API |
| Usage monitoring and feedback | No feedback or monitoring tab is described in the pages reviewed. | **Monitor** tab: per-question review, thumbs up/down, review requests, weekly digest, "Analyze Agent Usage". | Partial | Genie: not tested |
| Lifecycle | Draft and **published** stages, with sandbox testing of the draft. Item definition is available through the Fabric REST API. | Management APIs for create, configure and deploy across workspaces (CI/CD). No separate draft/published stage is described. | Partial | Fabric: verified (published-stage sources read back). Genie: verified, created through `/api/2.0/genie/agents` from `databricks/build_genie.py` |
| Programmatic Q&A | Published agent **MCP endpoint** (`/v1/mcp/workspaces/{ws}/dataagents/{id}/agent`). Python SDK. | **Conversation API** (chat mode), **Agent mode API**, **Genie Agent MCP server** (one agent; each call starts a new conversation unless you pass `conversation_id`), **Genie One MCP** (Genie Ontology). | Equivalent | Fabric: verified (MCP tool `DataAgent_HotelOperationsAgent`). Genie: verified, Conversation API (9/9 checks pass); MCP server not tested |
| Foundry integration | Foundry Fabric tool (`MicrosoftFabricPreviewTool`) with on-behalf-of identity passthrough. This repo uses the MCP endpoint through the Foundry toolbox. | Through the Genie MCP servers. | Partial | Fabric: verified in this repo's toolbox. Genie: not configured |
| Microsoft 365, Teams and Copilot Studio | Publish to the Microsoft Copilot Agent Store. Copilot Studio tool (Fabric IQ Data MCP). | Azure Databricks Genie plugin for Microsoft 365 Copilot, Databricks Genie Teams app, Copilot Studio connector for Genie Agents. | Equivalent | Not configured in either. |
| Data security | Queries run with the requesting user's permissions on each source. Sharing the agent does not grant data access. | Author's warehouse credentials are embedded for compute only. Data access is checked against each user's Unity Catalog permissions. Row filters and column masks apply. | Equivalent | Not tested with a second user. |
| Unstructured data | Azure AI Search index source (preview). | No native document source in the Genie Agent. Agent mode can use attached MCP tools. | Partial | Not configured in either. |
| Limits | 5 sources. Topics up to 1 million characters. | 50 tables or views, 100 instructions, 200 knowledge-store snippets, 500 benchmark questions, 50 subagents, 200,000 conversations. | n/a | — |
| Pricing model | Consumes Fabric capacity units. The Foundry integration needs F2 or higher. | Genie usage by people is free through 2027-01-31, then $0.07/DBU after 150 free DBUs per user per month. Service-principal usage is billed. SQL warehouse compute is billed separately (Serverless SQL $0.70/DBU in East US 2). | n/a | Fabric: F2 `hotelcapacity` (paused nightly by subscription governance automation). Genie: 2X-Small serverless warehouse, 5-minute auto-stop |

## 3. Context layer comparison: Fabric Ontology vs. Genie Ontology and Unity Catalog semantics

The two "ontologies" are different kinds of things.

- **Fabric Ontology** is a typed domain model: entity types, properties, relationships, synonyms, and
  bindings to physical tables. It can back a Graph model queried with GQL. A data agent can mount it as
  a **context source** (preview). The agent then writes SQL, KQL or DAX against the bound sources; the
  ontology does not execute queries.
- **Genie Ontology** is Databricks' context layer for Genie One, Genie Code and external agents. It
  combines **modeled knowledge** (Unity Catalog metric views, domains, Pages, certification) with
  **learned knowledge** (snippets mined from dashboards, queries and Genie Agents, ranked by authority).
  It is not a typed entity graph and has no GQL. Relationships are expressed as Unity Catalog primary
  and foreign keys and as Genie join relationships.

| Context element | Fabric | Databricks | Match | Verified here |
| --- | --- | --- | --- | --- |
| Entity definitions | Ontology entity types with properties | Unity Catalog tables with comments. Pages define business concepts. | Partial | Fabric: verified, 10 entities in `HotelOperationsOntology`. Genie: verified, 10 entity tables with PRIMARY KEY constraints and comments; Pages not created (no API) |
| Relationships | Ontology relationship types bound to key columns | Informational primary and foreign key constraints, which Genie also imports as join relationships | Partial | Fabric: verified, 8 relationships. Genie: verified, 8 FOREIGN KEY constraints with zero orphan rows (`databricks/ontology.sql`) |
| Graph query | Graph model with GQL | None. Traversal is done with SQL joins. | None | Fabric: the graph is **empty and not queryable** (`GraphNotQueryable`; one refresh was cancelled on 2026-12-14). Genie: n/a |
| Business glossary and acronyms | Agent instructions (acronym list in `stage_config.json`), Topics, ontology synonyms | Pages, general instructions, column and expression synonyms | Equivalent | Fabric: verified in instructions. Genie: verified, glossary in general instructions; Pages not created (no API) |
| Governed metrics | Power BI semantic model measures (DAX) | Unity Catalog **metric views**. Genie SQL expressions (measures). | Equivalent | Fabric: verified (Completed Stay Count 117,539; OCC 73.26%; Room Revenue 2,787,383,441.99, a raw sum of `room_revenue` across the 8 property currencies, not USD). Genie: verified, every Fabric measure compared by DAX matches exactly, including a 20-property slice |
| Business domains | Fabric domains (workspace and governance level) | Unity Catalog **domains** used as Genie Ontology context | Partial | Not configured in Fabric. Genie: verified, `Hotel` domain with `Operations` and `Guest Services` subdomains |
| Certification and trust | Endorsement of Fabric items | Unity Catalog certified and deprecated flags. Curated Genie Agents rank as authoritative. | Partial | Not configured in Fabric. Genie: verified, 40 tables and metric views certified |
| Learned context from usage | No documented equivalent | Genie Ontology learned snippets, knowledge mining | None (Databricks only) | Genie: not evaluated |
| How the agent uses it | Ontology mounted as a context source (preview) | Genie One and Genie Code search Genie Ontology. A Genie Agent uses its own knowledge store plus Unity Catalog metadata. | Partial | Fabric: **ontology not mounted** in the published agent by design (`fabric/data-agent/draft/instructions.md`). Genie: verified, join specs and metric views used in traversal answers |

## 4. Hotel configuration mapping

| Fabric artifact | Fabric context content | Databricks analog | Status |
| --- | --- | --- | --- |
| `HotelOperations` lakehouse | Operational master and event tables | `hotel_databricks_eastus2.hotel_operations` schema (12 managed Delta tables and aggregates) | Verified. Row counts match OneLake table by table (`databricks/initial_load.py`, `databricks/aggregate_refresh.py`, [README](../databricks/README.md#verified-parity)) |
| `HotelGuestServices` lakehouse | Guest, reservation, stay, folio, dispute, request and saga tables | `hotel_databricks_eastus2.hotel_guest_services` schema (28 tables, plus 7 `ops_*` views for the Fabric shortcuts) | Verified. Row counts match OneLake, and the action-mutable tables have no content differences (`databricks/deploy.py shortcuts`) |
| `HotelOperationsModel` semantic model | OCC, ADR, RevPAR, ALOS, revenue, completed stays, bookings, cancellations | Six metric views in `hotel_databricks_eastus2` (`*_metrics`) | Verified. Every compared DAX measure matches (`databricks/metric_views.sql`) |
| `HotelOperationsReport` | Two pages: Performance & bookings; Operations & service | AI/BI dashboard `Hotel Operations Dashboard`, same two pages, 9 and 10 visuals | Verified. All 19 datasets run and both pages render (`databricks/build_dashboard.py`) |
| `HotelOperationsOntology` | 10 entities, 8 relationships | 10 primary keys, 8 foreign keys, comments, domains `hotel`, `hotel-operations` and `hotel-guest-services`, certification (`databricks/ontology.sql`, `databricks/deploy.py governance`) | Verified. All foreign keys have zero orphans; 40 tables and metric views certified. Pages not created (no public API) |
| Agent instructions (`stage_config.json`, `instructions.md`) | Source routing, 2026-11-08 strict temporal boundary, full 20-property roster rule, saga handling, acronym compendium | Genie Agent `Hotel Operations Agent` general instructions | Verified. Ported in `databricks/build_genie.py`; temporal checks pass |
| Data source instructions and descriptions (`datasource.json` per source) | Authority boundaries, join keys, date semantics | Table and column comments, 8 join specs, general instructions (Genie has no per-source instruction slot) | Partial. Configured in `databricks/build_genie.py` and `databricks/ontology.sql`; per-source scoping is folded into agent-wide text |
| Few-shots (`fewshots.json`, 10–11 per source) | Natural-language-to-T-SQL pairs. DAX examples carried in semantic-model instructions. | 42 Genie example SQL queries (T-SQL qualified to the catalog; DAX and GQL translated to SQL) | Verified. All 42 execute (`databricks/build_genie.py`) |
| Topics (`fabric/data-agent/topics/*.md`) | Topic-scoped guidance for each lakehouse | Unity Catalog Pages would be the analog | Gap. Pages have no public API, so none were created; topic guidance is in Genie instructions and table comments instead |
| `quality-gates.json` isolation checks (7) | Expected terms per question | Genie benchmarks plus the same checks over the Conversation API | Same 7 checks plus 2 traversals (`databricks/verify_genie.py`). Genie: 9/9 in each of 3 runs on 2026-12-15. Fabric (same published MCP endpoint): 8/8 on 2026-12-14; on 2026-12-15 four runs scored 7/9, 8/9, 7/9 and 9/9. The misses vary from run to run: `family-reservation-room-count` returned the correct room count, hotel and dates but omitted the reservation ID in 3 of 4 runs; WO-HVAC was omitted from the in-stay trace once and included in the other 3 runs; one call returned HTTP 500. No Fabric answer contradicted the data. This is run-to-run variation, not a capability gap |

## 5. Gaps to state plainly in a demo

- Genie has no **per-source** instructions or Topics. Fabric per-source guidance has to be split across
  several Genie objects.
- Genie has no **GQL or graph** layer. Fabric has one, but in this tenant the Fabric graph is empty and
  the ontology is not mounted in the agent. Neither side demonstrates ontology-driven graph traversal
  today. Both answered through key joins. On 2026-12-15 Genie traced
  RES-INSTAY to GST-000006, STY-0000002, MR-HVAC and WO-HVAC in 3 of 3 runs. The
  Fabric agent traced the same chain in 3 of 4 runs; in one run it stopped at MR-HVAC.
  The source data has every link (`MR-HVAC.stay_id = STY-0000002`,
  `WO-HVAC.maintenance_request_id = MR-HVAC`), so the miss was run-to-run variation.
- Fabric can combine T-SQL, DAX and KQL in one agent. Genie runs Databricks SQL only, so it relies on
  metric views instead of DAX.
- Genie's prompt matching, trusted-asset verified answers, benchmarks UI and monitoring tab have no
  direct equivalent in the Fabric pages reviewed.

## 6. Full guest-services agent: Foundry vs. Databricks

The Genie Agent above is the data tool. The Foundry "Hotel Guest Services" agent that calls the
Fabric Data Agent was also rebuilt on Databricks. Details and IDs are in
[`databricks/README.md`](../databricks/README.md#guest-services-agent-foundry-agent-analog).

| Capability | Foundry | Databricks build | Status |
| --- | --- | --- | --- |
| Agent runtime | Foundry hosted agent (Agent Framework) | MLflow `ResponsesAgent` on Model Serving (`databricks/guest_agent/agent.py`) | Equivalent, verified |
| Model | Foundry model deployment | `databricks-qwen35-122b-a10b` (native, newest available); Claude needs Databricks model-access approval | Partial |
| Knowledge | Foundry IQ with property and validity filters | Vector Search index with the same filters enforced in the tool | Equivalent, verified |
| Data tool | Fabric Data Agent over MCP | Genie Agent over the Conversation API | Equivalent, verified |
| Reservation writes | Fabric notebook action | Serverless job with idempotency and reread | Equivalent, verified |
| Teams | Agent 365 bridge | Azure Bot plus relay container calling the endpoint as the signed-in user | Equivalent, verified; sign-in card and magic code, not SSO |
| Voice | Voice Live | None | No equivalent |
| Email and Work IQ | Work IQ tools | None; needs Frontier licenses and isn't a Databricks primitive | No equivalent |
| Evaluation | Foundry evaluators with hotel rubric | MLflow GenAI evaluation with the same rubric (`databricks/guest_agent/evaluate_agent.py`) | Equivalent, verified; results in `docs/databricks-agent-evals.md` |

Both agents use the same instructions, so they share some behaviors. The chain-wide branch of the
data tool, copied from the Foundry tool, always asked for reservation counts, so a "rooms in each
property" question returned booked room-nights. That was fixed in the Databricks build only. Neither
instruction set has a third-party privacy rule, so the Databricks agent answered yes or no about
another named guest's bookings.

## Sources

- [Fabric: Data agent context](https://learn.microsoft.com/fabric/data-science/data-agent-context)
- [Fabric: Add and configure data sources](https://learn.microsoft.com/fabric/data-science/data-agent-add-datasources)
- [Fabric: Use Ontology as context in a data agent](https://learn.microsoft.com/fabric/data-science/data-agent-ontology-sources)
- [Fabric: Evaluate your data agent](https://learn.microsoft.com/fabric/data-science/evaluate-data-agent)
- [Fabric: Consume a data agent in Copilot Studio](https://learn.microsoft.com/fabric/data-science/data-agent-microsoft-copilot-studio-tool)
- [Foundry: Use the Fabric data agent with Foundry agents](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/fabric)
- [Databricks: Create and manage a Genie Agent](https://learn.microsoft.com/azure/databricks/genie-agents/set-up)
- [Databricks: Tune Genie Agent quality](https://learn.microsoft.com/azure/databricks/genie-agents/tune-quality)
- [Databricks: Test and monitor a Genie Agent](https://learn.microsoft.com/azure/databricks/genie-agents/monitor)
- [Databricks: Genie Agents API](https://learn.microsoft.com/azure/databricks/genie-agents/conversation-api)
- [Databricks: Genie Agent MCP server](https://learn.microsoft.com/azure/databricks/agents/mcp-tools/genie-agent)
- [Databricks: Genie Ontology](https://learn.microsoft.com/azure/databricks/genie/genie-ontology/)
- [Databricks: Monitor Genie cost](https://learn.microsoft.com/azure/databricks/genie/monitor-cost)
- [Databricks: Genie on Microsoft 365 Copilot](https://learn.microsoft.com/azure/databricks/integrations/msft-m365-copilot)
