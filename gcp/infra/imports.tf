# Resources created before Terraform by the setup scripts. Remove a block if that resource doesn't
# exist in your project (import fails on a missing resource). hotel_semantic is not imported because
# it didn't exist yet; add a block like the ones below if the semantic build creates it first.

import {
  to = google_bigquery_dataset.hotel["operations"]
  id = "projects/${var.project_id}/datasets/${var.datasets.operations}"
}

import {
  to = google_bigquery_dataset.hotel["guest_services"]
  id = "projects/${var.project_id}/datasets/${var.datasets.guest_services}"
}

import {
  to = google_bigquery_dataset.hotel["test_operations"]
  id = "projects/${var.project_id}/datasets/${var.datasets.test_operations}"
}

import {
  to = google_bigquery_dataset.hotel["test_guest_services"]
  id = "projects/${var.project_id}/datasets/${var.datasets.test_guest_services}"
}

# Created by gcp/teams/create_wif.sh.
import {
  to = google_iam_workload_identity_pool.teams
  id = "projects/${var.project_id}/locations/global/workloadIdentityPools/teams-entra"
}

# The provider is created by create_wif.sh once the bot app ID exists; set wif_provider_exists = true then.
import {
  for_each = var.wif_provider_exists ? toset(["entra-oidc"]) : toset([])
  to       = google_iam_workload_identity_pool_provider.entra
  id       = "projects/${var.project_id}/locations/global/workloadIdentityPools/teams-entra/workloadIdentityPoolProviders/${each.key}"
}
