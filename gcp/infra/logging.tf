resource "google_logging_project_bucket_config" "default" {
  project        = var.project_id
  location       = "global"
  bucket_id      = "_Default"
  retention_days = var.log_retention_days

  depends_on = [google_project_service.enabled]
}

# Who read hotel data: BigQuery data-access audit logs (admin activity is always on).
resource "google_project_iam_audit_config" "bigquery" {
  project = var.project_id
  service = "bigquery.googleapis.com"

  audit_log_config {
    log_type = "DATA_READ"
  }
  audit_log_config {
    log_type = "DATA_WRITE"
  }
}

# Relay and actions errors, for alerting. The relay logs only error types and HTTP statuses.
resource "google_logging_metric" "service_errors" {
  project     = var.project_id
  name        = "hotel/service_errors"
  description = "Error log entries of the Teams relay and the actions service"
  filter      = <<-EOT
    resource.type="cloud_run_revision"
    resource.labels.service_name=("${google_cloud_run_v2_service.relay.name}" OR "${google_cloud_run_v2_service.actions.name}")
    severity>=ERROR
  EOT

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    labels {
      key        = "service"
      value_type = "STRING"
    }
  }
  label_extractors = {
    service = "EXTRACT(resource.labels.service_name)"
  }
}
