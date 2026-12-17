output "service_accounts" {
  description = "Workload service account emails."
  value       = local.sa
}

output "wif_sts_audience" {
  description = "Audience the Teams relay sends to Google STS."
  value       = "//iam.googleapis.com/${google_iam_workload_identity_pool_provider.entra.name}"
}

output "wif_teams_users" {
  description = "principalSet of the tenant's federated Teams users."
  value       = local.teams_users
}

output "artifact_registry" {
  description = "Docker repository for the relay and actions images."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.hotel.repository_id}"
}

output "relay_url" {
  description = "Cloud Run URL of the Teams relay (messaging endpoint = <url>/api/messages)."
  value       = google_cloud_run_v2_service.relay.uri
}

output "actions_url" {
  description = "Cloud Run URL of the actions service."
  value       = google_cloud_run_v2_service.actions.uri
}

output "actions_queue" {
  description = "Cloud Tasks queue for asynchronous action commits."
  value       = google_cloud_tasks_queue.actions.id
}

output "knowledge_bucket" {
  description = "GCS bucket holding the knowledge documents."
  value       = google_storage_bucket.knowledge.name
}

output "knowledge_data_store" {
  description = "Vertex AI Search data store of the knowledge documents."
  value       = google_discovery_engine_data_store.knowledge.name
}
