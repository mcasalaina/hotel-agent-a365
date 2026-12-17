# Google Cloud infrastructure (Terraform)

Terraform for the Google Cloud hotel agent project. It hasn't been applied yet: the project has no
billing account, so most APIs can't be enabled. `terraform validate` passes (google provider 7.x).
Terraform has no IDs hardcoded; they all come from `terraform.tfvars`, which is gitignored. Copy
`terraform.tfvars.example` to start.

| File | Resources |
|---|---|
| `apis.tf` | Required services (BigQuery, reservations, Agent Engine/Vertex AI, Run, Artifact Registry, Secret Manager, Tasks, Scheduler, Discovery Engine, Gemini Data Analytics, IAM/STS, logging, monitoring...) |
| `service_accounts.tf` | `sa-loader`, `sa-dataform`, `sa-actions`, `sa-agent`, `sa-relay`, `sa-eval`. Project-level roles are job/usage roles only (`bigquery.jobUser`, `aiplatform.user`, `discoveryengine.viewer`). Data access is per dataset (table below). The Agent Engine service agent can mint tokens for `sa-agent`. |
| `bigquery.tf` | Datasets `hotel_operations`, `hotel_guest_services`, `hotel_semantic`, `hotel_test_operations`, `hotel_test_guest_services`. Enterprise reservation `hotel-enterprise` (baseline 0, autoscale to `reservation_max_slots`) with a QUERY assignment for the project. |
| `imports.tf` | Imports for resources that already exist: the four datasets the data loader created, the WIF pool `teams-entra`, and (when `wif_provider_exists = true`) the provider `entra-oidc`. |
| `wif.tf` | WIF pool `teams-entra` + OIDC provider `entra-oidc` (Entra v2 issuer, audience = bot app ID, tenant condition). The tenant's federated users get `aiplatform.user` and `serviceUsageConsumer`. |
| `runtime.tf` | Artifact Registry `hotel` with cleanup. Secrets `teams-bot-client-secret` and `actions-confirmation-secret` (no versions; deploy scripts add them), each readable only by its service. Cloud Run `hotel-teams-relay` (public via `invoker_iam_disabled`, no `allUsers` binding, 0..`relay_max_instances`, session affinity) and `hotel-actions` (private; invokers `sa-agent` and `sa-actions`). Cloud Tasks queue `hotel-actions`. Cloud Scheduler `hotel-aggregate-refresh`. |
| `knowledge.tf` | Bucket `<project>-hotel-knowledge` and Vertex AI Search data store `hotel-knowledge`. |
| `logging.tf` | `_Default` log retention, BigQuery data access audit logs, and the log metric `hotel/service_errors`. |
| `budget.tf`, `modules/budget/` | Optional. Created only when `billing_account_id` is set. Monthly budget for the project with 50/80/100% alerts to billing admins and `budget_alert_emails`. |

Dataset grants:

| Dataset | Viewer | Editor |
|---|---|---|
| hotel_operations | sa-agent, sa-dataform | sa-loader, sa-actions |
| hotel_guest_services | sa-agent | sa-loader, sa-actions, sa-dataform |
| hotel_semantic | sa-agent, sa-eval | sa-loader, sa-dataform |
| hotel_test_* | sa-eval | sa-loader |

Container images and env updates are owned by the deploy scripts (`gcp/teams_relay/deploy.sh` and
the actions deploy). Terraform creates the services with a placeholder image and ignores later
image and env changes. The scheduler job is created paused (`refresh_job_paused = true`) until the
`refresh_aggregates` procedure exists. The Gemini data agent and the Agent Engine resource are
created by their own scripts, not by Terraform.

## Validate (offline)

```bash
cd gcp/infra
terraform fmt -check -recursive
terraform init -backend=false
terraform validate          # Success! The configuration is valid.
```

`tests/unit/test_gcp_infra.py` runs these, plus checks for the imports, budget thresholds, no
hardcoded IDs, and no project-wide data or secret roles.

## Apply after billing is enabled

1. Link billing (a human does this, not an agent), then create the WIF provider:
   `gcp/teams/create_bot.sh` and `gcp/teams/create_wif.sh` (see `gcp/teams/README.md`).
2. Fill in `terraform.tfvars`: project_id, project_number, entra_tenant_id, bot_app_id,
   `wif_provider_exists = true`, and optionally billing_account_id and budget_alert_emails. Add an
   import block for `hotel_semantic` if it has been created since.
3. Use a GCS backend for shared state. Create the bucket, then add `backend.tf`:
   `terraform { backend "gcs" { bucket = "<project>-tfstate" prefix = "hotel" } }`.
4. Run:
   ```bash
   terraform init
   terraform plan -out tfplan     # review: imports, adds, no destroys
   terraform apply tfplan
   ```
   The reservation starts billing autoscaled slots only when queries run. Set
   `enable_reservation = false` to stay on on-demand pricing.
5. Deploy the workloads: the ADK agent to Agent Engine as `sa-agent`, the actions service, and the
   relay (`RG=... AGENT_ENGINE_ID=... gcp/teams_relay/deploy.sh`). Then set `agent_engine_id`.

Notes:
- An org policy that restricts public Cloud Run ingress (Domain Restricted Sharing) doesn't block `invoker_iam_disabled`. If another policy blocks it, see the fallback in `gcp/teams/README.md`.
- `principalSet://.../attribute.tid/<tenant>` admits every user of the tenant to Agent Engine. The agent still enforces per-user authorization from the session identity. Narrow it to `attribute.oid/<oid>` principals for a pilot.
