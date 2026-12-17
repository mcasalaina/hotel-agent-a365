# Knowledge documents for the agent's Vertex AI Search tool (loaded by gcp/knowledge/ingest.py).

resource "google_storage_bucket" "knowledge" {
  project                     = var.project_id
  name                        = "${var.project_id}-hotel-knowledge"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  labels                      = { app = "hotel-agent" }

  depends_on = [google_project_service.enabled]
}

resource "google_storage_bucket_iam_member" "loader_writes_knowledge" {
  bucket = google_storage_bucket.knowledge.name
  role   = "roles/storage.objectAdmin"
  member = google_service_account.workload["sa-loader"].member
}

resource "google_discovery_engine_data_store" "knowledge" {
  project           = var.project_id
  location          = "global"
  data_store_id     = "hotel-knowledge"
  display_name      = "Hotel knowledge"
  industry_vertical = "GENERIC"
  content_config    = "CONTENT_REQUIRED"
  solution_types    = ["SOLUTION_TYPE_SEARCH"]

  depends_on = [google_project_service.enabled]
}

# The loader imports documents; there is no data-store-level IAM, so this is project-level.
resource "google_project_iam_member" "loader_imports_knowledge" {
  project = var.project_id
  role    = "roles/discoveryengine.editor"
  member  = google_service_account.workload["sa-loader"].member
}
