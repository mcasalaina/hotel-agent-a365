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
(`f60e994a-5997-48c2-8a94-3e349ffcba5c`) on 2026-12-14. "Genie: pending" means the Databricks
migration has not yet recorded live evidence for it; update these cells with evidence when it does.

Sources are the Microsoft Learn pages linked at the end, read on 2026-12-15. Both products change often,
so recheck preview features before a demo.

Tenant status: the Premium Databricks workspace and its Unity Catalog metastore
assignment are provisioned. The workspace API is temporarily unavailable, so
no Genie Agent, domain, Page, or dashboard is live. See the [Databricks
runbook](../databricks/README.md) for what was built locally and what is blocked.

## 1. Short answer to the two example questions

| Question | Fabric Data Agent | Genie Agent | Match |
| --- | --- | --- | --- |
| Does it have example queries? | Yes. Per data source, natural-language question plus SQL, KQL, DAX or GQL. The agent retrieves the closest examples by vector similarity. Query templates with parameters are preview-runtime only. | Yes. **Example SQL queries**, static or parameterized, each with optional **usage guidance**. A parameterized example used verbatim returns a **verified answer** (a "trusted asset"). Unity Catalog **SQL functions** can also be trusted assets. | **Equivalent**, and Genie adds the verified-answer badge and SQL functions. |
| Does it have data source instructions? | Yes. A separate instruction block per data source, sent whenever the agent queries that source. | **No per-source instruction field.** A Genie Agent queries one SQL engine over up to 50 tables, so its guidance is split across general text instructions, agent-level table and column descriptions, synonyms, join relationships, SQL expressions with their own instructions, and usage guidance on examples. | **Partial.** Port Fabric per-source text into those Genie objects. |

## 2. Agent feature matrix

| Area | Fabric Data Agent | Genie Agent | Match | Verified here |
| --- | --- | --- | --- | --- |
| Data sources | Up to 5 sources: lakehouse, warehouse, SQL database, mirrored database, KQL database, semantic model, Graph model (preview), Ontology (preview), Azure AI Search (preview). | Up to 50 Unity Catalog tables, views or metric views in one agent. MCP connections can be attached for Agent mode. Up to 50 other Genie Agents can be attached as **subagents** (Beta). | Partial | Fabric: verified, 3 published sources (two lakehouses and `HotelOperationsModel`). Genie: pending |
| Query languages | T-SQL, DAX, KQL, GQL, chosen per source. | Databricks SQL only. | Partial | Fabric: verified (T-SQL and DAX answers). Genie: pending |
| Source routing | Agent picks a source using agent instructions, data source descriptions, schema and examples. | No routing between engines. Genie chooses among tables in one catalog. Subagents give a parent/child routing pattern (Beta). | Partial | Fabric: verified (isolation checks hit the intended source). Genie: pending |
| Schema scoping | **Schema selection**: tables, views and functions per source. | Choose tables, views and metric views. **Hide columns** per agent without changing Unity Catalog. | Equivalent | Fabric: verified. Genie: pending |
| Agent-wide instructions | **Data agent instructions**, with a recommended objective / sources / terminology / response format. | **General instructions** text block. It counts as one of 100 instructions. | Equivalent | Fabric: verified (`fabric/data-agent/draft/Files/Config/draft/stage_config.json`). Genie: pending |
| Per-source instructions | **Data source instructions**. | No per-source field. Use table descriptions, SQL expression instructions, example usage guidance and general instructions. | Partial | Fabric: verified (`datasource.json` per source). Genie: pending |
| Source description for routing | **Data source description**. | Table descriptions (agent-level overrides of Unity Catalog comments). No source-level description. | Partial | Fabric: verified. Genie: pending |
| Table and column descriptions | **Schema object descriptions** for SQL sources. Semantic models use their own metadata. | Unity Catalog comments by default, overridable per agent. Column descriptions. | Equivalent | Fabric: configured in `fabric/data-agent/schema-descriptions.json`. Genie: pending |
| Synonyms | In the semantic model (Prep data for AI and linguistic metadata) and in the Ontology. No synonym field for SQL sources is described in the context docs. | Column synonyms and SQL expression synonyms in the knowledge store. | Partial | Fabric: not configured. Genie: pending |
| Value matching and spelling | No documented equivalent in the context docs reviewed. | **Prompt matching**: format assistance (sample values) and **entity matching** (up to 120 string columns, up to 1,024 values each). | None (Genie only) | Genie: pending |
| Large topic-scoped guidance | **Topics**: up to 1 million characters, retrieved by relevance and sent only for matching questions. SQL sources on NL2SQL only. | No exact equivalent. The closest options are Genie Ontology **Pages** (domain definitions retrieved as context) and scoped table, expression and example guidance. | Partial | Fabric: authored in `fabric/data-agent/topics/`. Native Topics readback is still unverified per `fabric/data-agent/README.md`. Genie: pending |
| Example queries | Static examples per source. Query templates are preview. Semantic-model DAX examples are preview. | Static and parameterized example SQL, with usage guidance. | Equivalent | Fabric: SQL few-shots configured (10–11 per source). The repo README says the runtime rejected native semantic-model few-shots, so the DAX examples live in instructions. Genie: pending |
| Verified or certified answers | Semantic model **verified answers** (Prep data for AI). They are not imported into data-agent source configuration. | **Trusted assets**: a parameterized example used verbatim, or a Unity Catalog SQL function, marked as a verified answer. | Partial | Fabric: not used. Genie: pending |
| Reusable logic | Semantic model measures in DAX. SQL views and functions can be selected for SQL sources. | Knowledge store **SQL expressions** (measures, filters, fields), **metric views**, Unity Catalog SQL functions. | Equivalent | Fabric: verified (`HotelOperationsModel` measures). Genie: pending |
| Join relationships | Text in data source instructions. Semantic model relationships. Ontology relationships when the ontology is mounted. | Knowledge store **join relationships** with cardinality. Unity Catalog primary and foreign keys are saved as joins automatically. | Equivalent | Fabric: joins described in instructions. Ontology not mounted. Genie: pending (`databricks/ontology.sql`) |
| AI-assisted authoring | **Build agent with AI**, plus the context-authoring skill in `skills-for-fabric`. | **Genie Code** suggests descriptions and examples at creation time. **Knowledge mining** suggests expressions and joins from thumbs-up responses and downloads. | Equivalent | Not used in either. |
| Multi-step reasoning | Agent orchestrates calls across sources, shown in run steps. | **Agent mode** (default) does multi-step reasoning and returns a report with citations. Chat mode for direct Q&A. | Partial | Fabric: verified. Genie: pending |
| Explainability | Run steps show the chosen source, generated query and errors. MCP responses include a result CSV and a deep link. | Editors can see the generated SQL. Agent mode cites sources. | Equivalent | Fabric: verified (result CSV and deep link returned over MCP). Genie: pending |
| Evaluation | `fabric-data-agent-sdk` `evaluate_data_agent` with ground-truth questions, an optional critic prompt, and a sandbox or production stage. | **Benchmarks**: up to 500 questions per agent with LLM-judge scoring, run history, and Genie Code analysis of a run. | Equivalent | Fabric: the repo's 7 isolation checks plus one traversal question all passed over MCP on 2026-12-14. Genie: pending |
| Usage monitoring and feedback | No feedback or monitoring tab is described in the pages reviewed. | **Monitor** tab: per-question review, thumbs up/down, review requests, weekly digest, "Analyze Agent Usage". | Partial | Genie: pending |
| Lifecycle | Draft and **published** stages, with sandbox testing of the draft. Item definition is available through the Fabric REST API. | Management APIs for create, configure and deploy across workspaces (CI/CD). No separate draft/published stage is described. | Partial | Fabric: verified (published-stage sources read back). Genie: pending |
| Programmatic Q&A | Published agent **MCP endpoint** (`/v1/mcp/workspaces/{ws}/dataagents/{id}/agent`). Python SDK. | **Conversation API** (chat mode), **Agent mode API**, **Genie Agent MCP server** (one agent; each call starts a new conversation unless you pass `conversation_id`), **Genie One MCP** (Genie Ontology). | Equivalent | Fabric: verified (MCP tool `DataAgent_HotelOperationsAgent`). Genie: pending |
| Foundry integration | Foundry Fabric tool (`MicrosoftFabricPreviewTool`) with on-behalf-of identity passthrough. This repo uses the MCP endpoint through the Foundry toolbox. | Through the Genie MCP servers. | Partial | Fabric: verified in this repo's toolbox. Genie: not configured |
| Microsoft 365, Teams and Copilot Studio | Publish to the Microsoft Copilot Agent Store. Copilot Studio tool (Fabric IQ Data MCP). | Azure Databricks Genie plugin for Microsoft 365 Copilot, Databricks Genie Teams app, Copilot Studio connector for Genie Agents. | Equivalent | Not configured in either. |
| Data security | Queries run with the requesting user's permissions on each source. Sharing the agent does not grant data access. | Author's warehouse credentials are embedded for compute only. Data access is checked against each user's Unity Catalog permissions. Row filters and column masks apply. | Equivalent | Not tested with a second user. |
| Unstructured data | Azure AI Search index source (preview). | No native document source in the Genie Agent. Agent mode can use attached MCP tools. | Partial | Not configured in either. |
| Limits | 5 sources. Topics up to 1 million characters. | 50 tables or views, 100 instructions, 200 knowledge-store snippets, 500 benchmark questions, 50 subagents, 200,000 conversations. | n/a | — |
| Pricing model | Consumes Fabric capacity units. The Foundry integration needs F2 or higher. | Genie usage by people is free through 2027-01-31, then $0.07/DBU after 150 free DBUs per user per month. Service-principal usage is billed. SQL warehouse compute is billed separately (Serverless SQL $0.70/DBU in East US 2). | n/a | Fabric: F2 `hotelcapacity` (paused nightly by MCAPS governance automation). Genie: pending |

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
| Entity definitions | Ontology entity types with properties | Unity Catalog tables with comments. Pages define business concepts. | Partial | Fabric: verified, 10 entities in `HotelOperationsOntology`. Genie: pending |
| Relationships | Ontology relationship types bound to key columns | Informational primary and foreign key constraints, which Genie also imports as join relationships | Partial | Fabric: verified, 8 relationships. Genie: pending (`databricks/ontology.sql`) |
| Graph query | Graph model with GQL | None. Traversal is done with SQL joins. | None | Fabric: the graph is **empty and not queryable** (`GraphNotQueryable`; one refresh was cancelled on 2026-12-14). Genie: n/a |
| Business glossary and acronyms | Agent instructions (acronym list in `stage_config.json`), Topics, ontology synonyms | Pages, general instructions, column and expression synonyms | Equivalent | Fabric: verified in instructions. Genie: pending |
| Governed metrics | Power BI semantic model measures (DAX) | Unity Catalog **metric views**. Genie SQL expressions (measures). | Equivalent | Fabric: verified (Completed Stay Count 117,539; OCC 73.26%; Room Revenue $2.79bn). Genie: pending |
| Business domains | Fabric domains (workspace and governance level) | Unity Catalog **domains** used as Genie Ontology context | Partial | Not configured in Fabric. Genie: pending |
| Certification and trust | Endorsement of Fabric items | Unity Catalog certified and deprecated flags. Curated Genie Agents rank as authoritative. | Partial | Not configured in Fabric. Genie: pending |
| Learned context from usage | No documented equivalent | Genie Ontology learned snippets, knowledge mining | None (Databricks only) | Genie: pending |
| How the agent uses it | Ontology mounted as a context source (preview) | Genie One and Genie Code search Genie Ontology. A Genie Agent uses its own knowledge store plus Unity Catalog metadata. | Partial | Fabric: **ontology not mounted** in the published agent by design (`fabric/data-agent/draft/instructions.md`). Genie: pending |

## 4. Hotel configuration mapping

| Fabric artifact | Fabric context content | Databricks analog | Status |
| --- | --- | --- | --- |
| `HotelOperations` lakehouse | Operational master and event tables | `hotel.hotel_operations` schema | Pending migration |
| `HotelGuestServices` lakehouse | Guest, reservation, stay, folio, dispute, request and saga tables | `hotel.hotel_guest_services` schema | Pending migration |
| `HotelOperationsModel` semantic model | OCC, ADR, RevPAR, ALOS, revenue, completed stays, bookings, cancellations | Unity Catalog metric views | Pending migration |
| `HotelOperationsReport` | Two pages: Performance & bookings; Operations & service | AI/BI (Lakeview) dashboard with two pages | Pending migration |
| `HotelOperationsOntology` | 10 entities, 8 relationships | Primary and foreign keys, comments, Pages, domains, certification (`databricks/ontology.sql`) | Pending migration |
| Agent instructions (`stage_config.json`, `instructions.md`) | Source routing, 2026-11-08 strict temporal boundary, full 20-property roster rule, saga handling, acronym compendium | Genie general instructions | Pending migration |
| Data source instructions and descriptions (`datasource.json` per source) | Authority boundaries, join keys, date semantics | Table descriptions, join relationships, SQL expression instructions, example usage guidance | Pending migration |
| Few-shots (`fewshots.json`, 10–11 per source) | Natural-language-to-T-SQL pairs. DAX examples carried in semantic-model instructions. | Genie example SQL queries; parameterized where a trusted verified answer is useful | Pending migration |
| Topics (`fabric/data-agent/topics/*.md`) | Topic-scoped guidance for each lakehouse | Pages plus scoped table and expression guidance | Pending migration |
| `quality-gates.json` isolation checks (7) | Expected terms per question | Genie benchmarks plus the same checks over the Conversation API or MCP | Pending migration |

## 5. Gaps to state plainly in a demo

- Genie has no **per-source** instructions or Topics. Fabric per-source guidance has to be split across
  several Genie objects.
- Genie has no **GQL or graph** layer. Fabric has one, but in this tenant the Fabric graph is empty and
  the ontology is not mounted in the agent. Neither side demonstrates ontology-driven graph traversal
  today. Fabric answered through key joins. The Databricks analog is designed
  for SQL joins and has not run in this tenant.
- Fabric can combine T-SQL, DAX and KQL in one agent. Genie runs Databricks SQL only, so it relies on
  metric views instead of DAX.
- Genie's prompt matching, trusted-asset verified answers, benchmarks UI and monitoring tab have no
  direct equivalent in the Fabric pages reviewed.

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
