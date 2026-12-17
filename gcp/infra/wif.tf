# Teams users reach Google Cloud as themselves: the relay exchanges each user's Entra v2 access
# token (aud = bot app ID) at Google STS for a federated token of
#   principal://iam.googleapis.com/projects/<number>/locations/global/workloadIdentityPools/teams-entra/subject/<oid>
# This is the Google Cloud analog of the Databricks account federation policy.

resource "google_iam_workload_identity_pool" "teams" {
  project                   = var.project_id
  workload_identity_pool_id = "teams-entra"
  display_name              = "Teams Entra users"
  description               = "Microsoft Entra users of the hotel Teams bot"

  depends_on = [google_project_service.enabled]
}

resource "google_iam_workload_identity_pool_provider" "entra" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.teams.workload_identity_pool_id
  workload_identity_pool_provider_id = "entra-oidc"
  display_name                       = "Entra ID (hotel tenant)"
  description                        = "Entra v2 access tokens issued for the Teams bot app"

  attribute_mapping = {
    "google.subject" = "assertion.oid"
    "attribute.tid"  = "assertion.tid"
    "attribute.oid"  = "assertion.oid"
    "attribute.upn"  = "assertion.preferred_username"
  }
  attribute_condition = "assertion.tid == '${var.entra_tenant_id}'"

  oidc {
    issuer_uri        = "https://login.microsoftonline.com/${var.entra_tenant_id}/v2.0"
    allowed_audiences = [var.bot_app_id]
  }
}

locals {
  # Every federated user of the tenant. Narrow this (e.g. attribute.oid/<oid>) to admit specific users.
  teams_users = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.teams.name}/attribute.tid/${var.entra_tenant_id}"
}

# Federated users call Agent Engine directly and bill the calls to this project.
resource "google_project_iam_member" "teams_users" {
  for_each = toset(["roles/aiplatform.user", "roles/serviceusage.serviceUsageConsumer"])

  project = var.project_id
  role    = each.value
  member  = local.teams_users
}
