locals {
  dataset_descriptions = {
    operations          = "Hotel operations source tables (reservations, stays, billing, maintenance)."
    guest_services      = "Guest-services tables, shortcut views and curated aggregates."
    semantic            = "Semantic layer: KPI views and measures for the data agent."
    test_operations     = "Synthetic operations data for evaluations."
    test_guest_services = "Synthetic guest-services data for evaluations."
  }
}

resource "google_bigquery_dataset" "hotel" {
  for_each = var.datasets

  project     = var.project_id
  dataset_id  = each.value
  location    = var.bigquery_location
  description = local.dataset_descriptions[each.key]

  labels = {
    app  = "hotel-agent"
    tier = startswith(each.key, "test_") ? "test" : "prod"
  }

  # The loaders create and replace tables; Terraform owns only the dataset.
  delete_contents_on_destroy = false

  lifecycle {
    ignore_changes = [access, default_table_expiration_ms, labels]
  }

  depends_on = [google_project_service.enabled]
}

resource "google_bigquery_reservation" "enterprise" {
  count = var.enable_reservation ? 1 : 0

  project           = var.project_id
  name              = "hotel-enterprise"
  location          = var.bigquery_location
  edition           = "ENTERPRISE"
  slot_capacity     = 0
  ignore_idle_slots = false

  autoscale {
    max_slots = var.reservation_max_slots
  }

  depends_on = [google_project_service.enabled]
}

resource "google_bigquery_reservation_assignment" "project_queries" {
  count = var.enable_reservation ? 1 : 0

  project     = var.project_id
  location    = var.bigquery_location
  reservation = google_bigquery_reservation.enterprise[0].id
  assignee    = "projects/${var.project_id}"
  job_type    = "QUERY"
}
