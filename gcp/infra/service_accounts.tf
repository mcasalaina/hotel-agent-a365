# One service account per workload. Project-level roles are limited to job/usage roles; data access
# is granted per dataset, bucket, secret, queue or service.

locals {
  service_accounts = {
    sa-loader   = "Loads hotel data into BigQuery and the knowledge store"
    sa-dataform = "Refreshes curated aggregates and semantic views"
    sa-actions  = "Runs the hotel write-actions Cloud Run service"
    sa-agent    = "Runtime identity of the ADK hotel agent on Agent Engine"
    sa-relay    = "Runs the Teams relay Cloud Run service"
    sa-eval     = "Runs evaluations against the test datasets"
  }

  project_roles = {
    "sa-loader"   = ["roles/bigquery.jobUser"]
    "sa-dataform" = ["roles/bigquery.jobUser"]
    "sa-actions"  = ["roles/bigquery.jobUser"]
    "sa-agent"    = ["roles/bigquery.jobUser", "roles/aiplatform.user", "roles/discoveryengine.viewer"]
    "sa-relay"    = []
    "sa-eval"     = ["roles/bigquery.jobUser", "roles/aiplatform.user"]
  }

  # dataset role -> { dataset key -> [service accounts] }
  dataset_grants = flatten([
    for role, by_dataset in {
      "roles/bigquery.dataViewer" = {
        operations          = ["sa-agent", "sa-dataform"]
        guest_services      = ["sa-agent"]
        semantic            = ["sa-agent", "sa-eval"]
        test_operations     = ["sa-eval"]
        test_guest_services = ["sa-eval"]
      }
      "roles/bigquery.dataEditor" = {
        operations          = ["sa-loader", "sa-actions"]
        guest_services      = ["sa-loader", "sa-actions", "sa-dataform"]
        semantic            = ["sa-loader", "sa-dataform"]
        test_operations     = ["sa-loader"]
        test_guest_services = ["sa-loader"]
      }
      } : [
      for dataset, accounts in by_dataset : [
        for account in accounts : { role = role, dataset = dataset, account = account }
      ]
    ]
  ])
}

resource "google_service_account" "workload" {
  for_each = local.service_accounts

  project      = var.project_id
  account_id   = each.key
  display_name = each.key
  description  = each.value

  depends_on = [google_project_service.enabled]
}

resource "google_project_iam_member" "workload" {
  for_each = {
    for pair in flatten([
      for account, roles in local.project_roles : [for role in roles : { account = account, role = role }]
    ]) : "${pair.account}/${pair.role}" => pair
  }

  project = var.project_id
  role    = each.value.role
  member  = google_service_account.workload[each.value.account].member
}

resource "google_bigquery_dataset_iam_member" "workload" {
  for_each = { for g in local.dataset_grants : "${g.dataset}/${g.role}/${g.account}" => g }

  project    = var.project_id
  dataset_id = google_bigquery_dataset.hotel[each.value.dataset].dataset_id
  role       = each.value.role
  member     = google_service_account.workload[each.value.account].member
}

# Agent Engine runs the agent as sa-agent; its service agent must be able to mint tokens for it.
resource "google_service_account_iam_member" "agent_engine_uses_sa_agent" {
  service_account_id = google_service_account.workload["sa-agent"].name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:service-${var.project_number}@gcp-sa-aiplatform-re.iam.gserviceaccount.com"

  depends_on = [google_project_service.enabled]
}

# Cloud Tasks attaches an OIDC token for sa-actions to the callback, so sa-actions must act as itself.
resource "google_service_account_iam_member" "actions_acts_as_self" {
  service_account_id = google_service_account.workload["sa-actions"].name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.workload["sa-actions"].member
}
