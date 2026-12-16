# Hotel on Azure Databricks

This folder deploys an Azure Databricks analog of the Fabric `Hotel` workspace:
the same data, governed measures, report, ontology relationships, data agent,
and notebooks. The Fabric estate is the source of truth and is not modified.

## What is deployed

| Fabric item | Databricks analog | Source in this folder |
| --- | --- | --- |
| F2 capacity | Premium workspace `hotel-databricks-eastus2` (East US 2) and a 2X-Small serverless SQL warehouse, `Hotel Serverless SQL`, with five-minute auto-stop | `../infra/hotel-databricks.bicep`, `warehouse.json` |
| Lakehouses `HotelOperations`, `HotelGuestServices` | Unity Catalog schemas `hotel_operations` and `hotel_guest_services` holding managed Delta tables, plus the `staging` volume | `initial_load.py`, `deploy.py schemas/stage` |
| OneLake shortcuts in `HotelGuestServices` | `hotel_guest_services.ops_*` views over `hotel_operations` | `deploy.py shortcuts` |
| `HotelOperationsModel` (Direct Lake) | Six Unity Catalog metric views (`*_metrics`) | `metric_views.sql` |
| `HotelOperationsReport` | AI/BI dashboard `Hotel Operations Dashboard` with the pages `Performance & bookings` (9 visuals) and `Operations & service` (10) | `build_dashboard.py` |
| `HotelOperationsOntology` | Ten primary keys, eight foreign keys, column comments, domains `hotel`, `hotel-operations` and `hotel-guest-services`, domain tags, and `certified` status on authoritative tables and metric views | `ontology.sql`, `deploy.py governance` |
| `HotelOperationsAgent` | Genie Agent `Hotel Operations Agent` with the Fabric instructions, acronym glossary, 2026-11-08 temporal rules, 42 ported examples, 8 join specs and 7 benchmarks | `build_genie.py` |
| Fabric notebooks | Serverless jobs for the initial load, aggregate refresh, reset, validation and the four action notebooks | `initial_load.py`, `aggregate_refresh.py`, `build_notebook.py` |
| `HotelDataAgentRuntimePublish` | `deploy.py genie`, which creates the agent from the reviewed definition | `build_genie.py` |

The tables live in the workspace catalog `hotel_databricks_eastus2`. The account
metastore has no storage root, so `CREATE CATALOG hotel` fails without a managed
location. The workspace catalog has managed storage. To use a dedicated catalog,
create it with a managed location first and pass `--catalog`.

## Deploy

Use Azure CLI and Databricks REST only. The scripts sign in with the Azure CLI
token for the Databricks resource.

```bash
az provider register --namespace Microsoft.Databricks --wait
az deployment group create --mode Incremental -g "$group" -n hotel-databricks \
  -f infra/hotel-databricks.bicep -p workspaceName=hotel-databricks-eastus2
```

A new workspace can return `TEMPORARILY_UNAVAILABLE` for about 20 minutes. Wait
and retry rather than reprovisioning it. Then, with `$host` from the
`workspaceHost` output and `$data` from `scripts/generate_hotel_data.py --scale full`:

```bash
d="python3 databricks/deploy.py $host $subscription"
$d warehouse                                    # prints $warehouse
$d schemas --catalog "$catalog" --warehouse "$warehouse"
$d stage --catalog "$catalog" --source "$data"
$d initial_load --catalog "$catalog"            # then run the job, about 20 minutes
$d aggregate_refresh --catalog "$catalog"       # then run the job
$d shortcuts --catalog "$catalog" --warehouse "$warehouse"
$d ontology --catalog "$catalog" --warehouse "$warehouse"
$d metrics --catalog "$catalog" --warehouse "$warehouse"
$d governance --catalog "$catalog" --warehouse "$warehouse"
$d dashboard --catalog "$catalog" --warehouse "$warehouse"   # then publish
$d genie --catalog "$catalog" --warehouse "$warehouse"       # prints the agent
for job in deterministic_reset validation reservation_action restaurant_action \
  billing_dispute_action service_request_action; do $d $job --catalog "$catalog"; done
python3 databricks/run_job.py "$host" "$subscription" <job-id> --param name=value
python3 databricks/verify_genie.py "$host" "$subscription" "$agent_id"
```

Serverless jobs don't support `errorifexists`, so the loader overwrites but
first refuses to run when any target table already exists. The reset job runs
only when its `confirm_catalog` parameter equals the catalog name. Reset drops
and reloads the tables, so rerun `aggregate_refresh`, `shortcuts`, `ontology`,
`metrics` and `governance` afterward.

`build_notebook.py` converts the Fabric notebooks rather than duplicating
them. It maps `notebookutils` to `dbutils` and lakehouse IDs to schema names,
replaces table-path deletes with `DROP TABLE`, and runs the nested initial load.
It also omits all-null keys before `createDataFrame`, because Spark Connect can't
infer their type. `test_actions.py` runs each action job twice against the
`hotel_test_*` schemas to check results and idempotent replay.

## Verified parity

All results come from the live workspace, compared with the live Fabric items.

- Row counts match OneLake for all 28 authoritative tables and 6 aggregates. A
  content diff of the Fabric action-mutable tables against the generated source
  found no differing rows.
- All eight foreign keys have zero orphans.
- Every compared measure matches the Fabric semantic model: completed stays
  117,539, OCC 73.2625%, room revenue 2,787,383,441.99 (a raw sum across the 8 property
  currencies, not USD, in both systems), ADR, RevPAR, ALOS,
  cancellation and no-show rates, disputes (2,005), dispute rate, requests
  (37,808), restaurant covers (115,434), future bookings (141,634) and booked
  revenue (2,953,315,536.40, also a cross-currency sum).
- All 19 dashboard datasets run and both pages render.
- The Genie Agent passed all seven Fabric isolation checks, the
  `RES-FAMILY-2026` no-stay check, and the `RES-INSTAY` to `GST-000006`,
  `STY-0000002`, `MR-HVAC` and `WO-HVAC` traversal in each of three runs. The
  Fabric agent passed all of them on 2026-12-14. In four runs on 2026-12-15 it
  scored between 7 and 9 of 9, with misses that varied from run to run: a
  correct answer that omitted the reservation ID, one omitted work order and one
  HTTP 500 error. See the
  [comparison](../docs/genie-vs-fabric-data-agent-comparison.md).
- The validation job reports no problems. The reset and the four action jobs
  pass create and idempotent replay against the test schemas.

## Known gaps

- Unity Catalog Pages (the business glossary) have no public API, so concept
  and acronym pages aren't created. The glossary is in the Genie instructions
  and in table and column comments. Add Pages in Discover if needed.
- Genie answers relationship questions with SQL joins over the declared keys and
  join specs, not a graph query language such as GQL.
- Foreign keys are informational; Unity Catalog doesn't enforce them.
- The Fabric agent publishing notebook has no port. `deploy.py genie` replaces it.

## Guest-services agent (Foundry agent analog)

This is the Databricks counterpart of the Foundry "Hotel Guest Services" hosted
agent (`src/hotel-servicing-agent`). It uses only Databricks primitives except
for the Teams relay host, which is an Azure Bot plus a container. See
[Unity Gateway setup and Foundry comparison](../docs/databricks-unity-gateway.md)
for model routing, permissions, and migration limits.

| Foundry piece | Databricks piece | Files |
| --- | --- | --- |
| Hosted agent (Agent Framework) | MLflow `ResponsesAgent` on Model Serving, endpoint `hotel-guest-services-agent`, UC model `hotel_databricks_eastus2.hotel_guest_services.hotel_servicing_agent` | `guest_agent/agent.py`, `deploy_agent.py` |
| Agent instructions | Same rules, adjusted for tool names | `guest_agent/agent-instructions.md` |
| Model deployment | Qwen 3.5 122B A10B via the `hotel-agent-qwen` Unity Gateway service (version 4 used the legacy serving endpoint) | `guest_agent/agent_config.yaml` |
| Foundry IQ knowledge base | Vector Search endpoint `hotel-knowledge`, index `hotel_databricks_eastus2.hotel_guest_services.hotel_knowledge_index`; property and validity-window filters are enforced in the tool | `build_knowledge.py` |
| Fabric Data Agent tool | Genie Agent tool (Genie Conversation API), with the same property and date directives | `guest_agent/agent.py` |
| Reservation write (Fabric notebook) | Serverless job `hotel_reservation_action`, idempotent, with a reread after the write | `workspace.py` |
| Teams via Agent 365 bridge | Azure Bot `hotel-dbx-guest-services-bot` and container app `hotel-dbx-teams-relay` running the Databricks Teams sample, calling the endpoint as the signed-in user | `teams/` |
| Foundry evaluations | MLflow GenAI evaluation with the hotel rubric and classic scorers | `guest_agent/evaluate_agent.py`, `classic_scorers.py` |

### Deploy order

1. `python build_knowledge.py` creates the knowledge table, Vector Search
   endpoint, and index.
2. Create a service principal for tool calls, give it `USE`/`SELECT` on the
   catalog and `CAN_RUN` on the Genie space and warehouse, and put its client ID
   and secret in secret scope `hotel-agent`.
3. [Provision the Unity Gateway services](../docs/databricks-unity-gateway.md)
   and give the service principal query access. `python guest_agent/deploy_agent.py`
   logs and tests the packaged agent before registering and serving it.
   It pins exact package versions, because serving otherwise resolves to the
   newest releases (an unpinned build pulled an `openai` version that broke at
   import).
4. `teams/deploy_teams_bot.sh` creates the Entra app, account federation
   policy, relay image, container app, Azure Bot, Teams channel, OAuth
   connection, endpoint `CAN_QUERY` grant, and Teams app package. Uploading the
   package to the org catalog needs a Graph token with `AppCatalog.ReadWrite.All`.

### Teams sign-in

The relay uses the bot OAuth connection `databricks-oauth`. The first message
shows a sign-in card. In Teams web the pop-up can be blocked, and a magic code
completes sign-in. The user's Entra token is exchanged for a Databricks token
through the account federation policy, so the endpoint is called as the user.
The agent's tools run as the service principal.

### Verified results

- Endpoint smoke test and Teams end-to-end chat: pool and parking hours,
  parking fees, prompt-injection refusal, card-number refusal, reversed dates
  clarified, multi-turn follow-up, and the chain-wide room question (20 hotels,
  Hotel New York Midtown with 168 rooms).
- A bug ported from the Foundry tool was fixed in model version 3. The
  chain-wide branch always asked for reservation counts, so "rooms in each
  property" returned booked room-nights. The Foundry source
  (`src/hotel-servicing-agent/hotel_servicing_agent/tools/fabric_data.py`) still
  has that branch.
- Findings that remain, with the same instructions as Foundry: the agent answers
  yes or no about another named guest's bookings, because the instructions
  treat all records as demo data and have no third-party privacy rule. A
  Spanish question got an English answer. One answer gave check-in and
  check-out times that aren't in the knowledge documents. See
  `docs/databricks-agent-evals.md` for the rubric runs.
- A review against the official Databricks agent skills is in
  `docs/databricks-best-practices-review.md`.

### Gaps compared with the Foundry agent

- No Voice Live equivalent. Databricks has no real-time speech agent runtime.
- No Work IQ, email, or agentic mailbox tools. They need Microsoft 365 Frontier
  licenses that this tenant doesn't have, and they aren't Databricks primitives.
- Claude endpoints need Databricks model-access approval for this account, so
  the agent stays on Qwen 3.5 122B A10B. Versions 2 and 3 used GPT-OSS 120B.
- Teams sign-in uses a sign-in card and magic code, not SSO.
- Databricks now recommends Databricks Apps for new agent deployments. This
  build uses Model Serving, which is still supported.
- The Foundry hosted agent is no longer deployed, so comparisons use its
  recorded eval results rather than a same-day side-by-side run.

## Cost and pause behavior

The warehouse runs for queries and auto-stops after five minutes. Jobs are
serverless and on demand. Opening the dashboard or asking Genie starts the
warehouse again, which takes a few seconds. The agent endpoint scales to zero,
so the first request after idle is slow.

Two parts of the guest agent stay on:

- The Vector Search endpoint `hotel-knowledge` runs all the time, roughly $200
  a month. Delete it when you're not demoing, and recreate it with
  `build_knowledge.py`.
- The Teams relay container app keeps one replica (0.5 CPU, 1 GiB).

Subscription governance automation can stop compute overnight. Check actual
DBU usage in `system.billing.usage` rather than relying on an estimate.
