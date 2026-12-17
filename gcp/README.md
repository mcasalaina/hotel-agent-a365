# Hotel estate on Google Cloud

A like-for-like Google Cloud build of the hotel data estate already deployed on
Microsoft Fabric (`fabric/`) and Azure Databricks (`databricks/`): the same
synthetic data, semantic model, ontology, data agent, guest-services agent and
Microsoft Teams bot. All data is synthetic demo data.

Real project, tenant and app identifiers live only in `gcp/config.json`
(gitignored). Copy `gcp/config.example.json` and fill it in.

## Component mapping

| Fabric / Databricks | Google Cloud | Folder |
|---|---|---|
| Lakehouses / Unity Catalog schemas | BigQuery datasets `hotel_operations`, `hotel_guest_services` (+ isolated `hotel_test_*`) | `load/`, `sql/` |
| Load, reset, validation and aggregate-refresh notebooks/jobs | `bq_loader.py` CLI (`datasets`, `load`, `views`, `aggregates`, `validate`, `reset`) | `load/` |
| Direct Lake model / metric views | Governed `hotel_semantic` views and `hotel_measures` table function | `semantic/` |
| Power BI report / AI/BI dashboard | Data Studio report spec (19 visuals, two pages) | `report/` |
| Fabric Ontology / Genie Ontology | BigQuery property graph `hotel_graph` (10 nodes, 8 edges) | `graph/` |
| OneLake catalog / Unity Catalog metadata | Dataplex Universal Catalog glossary, aspect types, descriptions | `catalog/` |
| Fabric Data Agent / Genie space | Conversational Analytics data agent | `data_agent/` |
| Four write actions | Cloud Run `hotel-actions` service with ledger, lock, idempotency and audit tables | `actions/` |
| Foundry IQ / Vector Search knowledge | Vertex AI Search data store with property and validity-window filters | `knowledge/` |
| Foundry hosted agent / Databricks agent | ADK agent on Agent Engine, Gemini 4 Hydrogen (`global` endpoint) | `agent/` |
| Teams bot | Azure Bot channel registration (proxy only) + Cloud Run relay + Workload Identity Federation from Entra ID | `teams/`, `teams_relay/` |
| Foundry / Databricks evaluations | Shared benchmark, rubric and standard suites | `eval/` |
| Infrastructure | Terraform (APIs, service accounts, WIF, buckets, budget) | `infra/` |

## Status

Built and verified against a project with **no billing account** (BigQuery
sandbox). Everything that the sandbox allows is live; the rest is code-complete
and unit-tested.

Live and verified:

- Data: 28 tables, 7 shortcut views and 6 aggregates in prod and test datasets.
  148/148 validation checks pass on each: row counts, primary keys, the 8
  ontology foreign keys, the Fabric validation-notebook business checks, row
  fingerprints against the generator CSVs, and headline measures.
- Semantic layer: every reference measure reconciles exactly with Fabric and
  Databricks (occupancy 73.2625%, ALOS 2.589, completed stays 117,539, booked
  revenue 2,953,315,536.40). Revenue totals mix currencies and are not USD.
- Graph: `hotel_graph` created; node and edge counts match the tables, and four
  GQL traversals match their SQL equivalents.
- Data agent: 9/9 benchmark reference queries and 42/42 example queries execute
  against the live tables.
- Teams proxy: Entra app, Azure Bot with Teams channel, and the Workload
  Identity Federation provider exist. No client secret and no messaging
  endpoint yet.

Blocked until billing is linked: Dataplex catalog apply, BigQuery DML (write
actions, ledger), Vertex AI / Gemini, Agent Engine, Conversational Analytics
API, Vertex AI Search, Cloud Run, Secret Manager, Cloud Tasks, and the
Enterprise reservation for graph workloads. Sandbox tables expire after 60
days; rerun `load --replace` or `reset` to rebuild.

## Known gaps versus Fabric and Databricks

- Data Studio has no report-creation API; the report is built by hand from
  `report/` and compared by screenshot.
- Conversational Analytics has no native Topics, measure or join objects; that
  guidance is carried in the agent instructions, and per-source routing is
  guidance rather than enforcement. Data access is enforced by BigQuery IAM.
- Write actions stay disabled in Teams until the relay passes signed user
  claims (scopes and authorized guest IDs) to the agent and actions service.
- No Work IQ or email tools; knowledge search returns snippets, not summaries.

## After billing is linked

1. `infra/`: `terraform apply` (set `wif_provider_exists = true`).
2. `catalog/`: apply glossary, aspects and descriptions.
3. `actions/`: run `sql/ddl.sql`, deploy the service, run `live_test.py --confirm-live`.
4. `knowledge/`: ingest the 95 documents and create the search app.
5. `data_agent/`: `python -m gcp.data_agent.deploy`.
6. `agent/`: `deploy.py` to Agent Engine.
7. `teams_relay/` and `teams/`: deploy the relay, create the bot secret, set
   the bot endpoint, build and install the Teams app.
8. `eval/` and `teams/README.md`: run the benchmark, rubric and standard
   suites, then the browser-only Teams test plan.

Each folder's README has exact commands. Unit tests:
`python -m pytest tests/unit/test_gcp_*.py -q`.
