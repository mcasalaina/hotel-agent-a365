# Hotel on Azure Databricks

The Premium workspace was provisioned in East US 2. The Databricks account API
reported it as `RUNNING`, confirmed the Unity Catalog metastore assignment, and
confirmed the workspace administrator. The account-level partner-powered AI
setting was already enabled and enforced. It was not changed.

The workspace UI and workspace APIs did not finish loading. The account listing
worked, but workspace endpoints returned `Did not find workspace with specified
org ID` and then `TEMPORARILY_UNAVAILABLE`. No repository data was uploaded. No
warehouse, metrics, dashboard, Genie Agent, job, domain, Page, or certification
was created or verified in the workspace.

## Provision the workspace

Use the approved subscription and the existing East US 2 resource group. Use
Azure CLI, not the Azure Portal:

```bash
az provider register --namespace Microsoft.Databricks --wait
az provider register --namespace Microsoft.Compute --wait
az deployment group validate -g "$group" -f infra/hotel-databricks.bicep \
  -p workspaceName=hotel-databricks-eastus2
az deployment group what-if -g "$group" -f infra/hotel-databricks.bicep \
  -p workspaceName=hotel-databricks-eastus2
az deployment group create --mode Incremental -g "$group" -n hotel-databricks \
  -f infra/hotel-databricks.bicep -p workspaceName=hotel-databricks-eastus2
```

Use the `workspaceHost` deployment output as `$host`. Confirm that the Databricks
web workspace opens and the Unity Catalog and SQL warehouse APIs respond before
proceeding. Reuse the provisioned workspace after a transient failure. Do not
reprovision it just because the workspace API is temporarily unavailable.

## Load and deploy the reviewed artifacts

These are staged deployment instructions, not a record of a successful run.
Use valid checked-in-source exports, or generate and validate the full synthetic
CSV dataset locally with the commands in [data/README.md](../data/README.md).
The migration does not copy data from OneLake. The raw files can differ from
live Fabric action state. Do not treat matching counts as proof of content parity.

Use a workspace catalog with managed storage, or first create a dedicated `hotel`
catalog with managed storage. On an automatically enabled workspace, the
workspace catalog can have managed storage even if the metastore has none.
In the following commands, use the actual `$catalog` name and `$subscription`.

1. Run `python3 databricks/deploy.py "$host" "$subscription" warehouse` and
   capture the returned `$warehouse` ID. The spec caps the warehouse at one
   2X-Small serverless cluster with five-minute auto-stop.
2. Run `deploy.py` with the same host and subscription for `schemas`, passing
   `--catalog "$catalog" --warehouse "$warehouse"`. Then run `stage` passing
   `--catalog "$catalog" --source <generated-data-directory>`.
3. Use the `initial_load` component to import its notebook and create an
   on-demand serverless job. Run that job and check the returned table counts
   before proceeding. The initial loader intentionally refuses to overwrite
   existing tables. Check and resolve any partial-load state before retrying.
4. Create and run the `aggregate_refresh` job against the same catalog. Apply
   `ontology` only to a validated new load. Apply `metrics`, run a direct
   `MEASURE` query against each metric view, and compare the results with
   `HotelOperationsModel`. `Dispute Rate` spans two different fact grains and is
   not included in the draft metric views.
5. Create `dashboard` and `genie` using the warehouse and catalog. Review the
   dashboard in the workspace with both pages and all 19 visuals before
   publishing. Publish with viewer data permissions, not owner credentials.
   The Genie definition keeps write jobs and staging out of its data sources.
6. Run `python3 databricks/verify_genie.py "$host" "$subscription" "$agent_id"`
   after confirming the deployed agent ID. Compare the output, actual generated
   SQL, and query results against the Fabric isolation check results. The Genie
   runner checks terms and query execution. It does not by itself prove correct
   source routing or parity with Fabric.

The relationship SQL registers ten entity keys and eight informational
relationships. Validate uniqueness and orphan keys before depending on them.
Genie joins are not GQL. The raw `RES-FAMILY-2026` fixture links to `GST-000001`
but has no stay row. The separate `RES-INSTAY` fixture reaches `STY-0000002`,
`MR-HVAC`, and `WO-HVAC`. Never conflate the two.

Domain and Page publication, catalog certification, and the reset, validation,
and four action job ports still require implementation and live testing. The
Fabric agent baseline, comparison scope, and demo fallbacks are documented in
the [comparison](../docs/genie-vs-fabric-data-agent-comparison.md) and
[demo outline](../docs/genie-vs-fabric-data-agent-demo-outline.md).

## Cost and pause behavior

Keep the warehouse on auto-stop, run jobs on demand, and stop the warehouse
when finished. Opening the dashboard or running Genie queries can start the
warehouse again. Check actual DBU and storage usage rather than treating the
original estimate as a cap. Do not disable the existing governance delegation.
