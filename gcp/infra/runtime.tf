locals {
  sa = { for k, v in google_service_account.workload : k => v.email }
}

resource "google_artifact_registry_repository" "hotel" {
  project       = var.project_id
  location      = var.region
  repository_id = "hotel"
  format        = "DOCKER"
  description   = "Images for the Teams relay and the actions service"

  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }
  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "2592000s"
    }
  }

  depends_on = [google_project_service.enabled]
}

# --- Secrets (values are added by the deploy scripts, never by Terraform) -----------------------

resource "google_secret_manager_secret" "bot_client_secret" {
  project   = var.project_id
  secret_id = "teams-bot-client-secret"
  labels    = { app = "hotel-agent", component = "teams-relay" }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_iam_member" "relay_reads_bot_secret" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.bot_client_secret.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.workload["sa-relay"].member
}

resource "google_secret_manager_secret" "actions_confirmation_secret" {
  project   = var.project_id
  secret_id = "actions-confirmation-secret"
  labels    = { app = "hotel-agent", component = "actions" }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_iam_member" "actions_reads_confirmation_secret" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.actions_confirmation_secret.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.workload["sa-actions"].member
}

# --- Cloud Run: Teams relay ------------------------------------------------------------------

resource "google_cloud_run_v2_service" "relay" {
  project             = var.project_id
  name                = "hotel-teams-relay"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  # Azure Bot Service can't present a Google identity; the app validates the Bot Framework JWT.
  invoker_iam_disabled = true

  template {
    service_account                  = local.sa["sa-relay"]
    session_affinity                 = true
    max_instance_request_concurrency = 40
    timeout                          = "300s"

    scaling {
      min_instance_count = 0
      max_instance_count = var.relay_max_instances
    }

    containers {
      image = var.placeholder_image

      resources {
        limits            = { cpu = "1", memory = "512Mi" }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      dynamic "env" {
        for_each = {
          GOOGLE_CLOUD_PROJECT        = var.project_id
          GOOGLE_CLOUD_PROJECT_NUMBER = var.project_number
          GOOGLE_CLOUD_LOCATION       = var.region
          AGENT_ENGINE_ID             = var.agent_engine_id
          ENTRA_TENANT_ID             = var.entra_tenant_id
          BOT_APP_ID                  = var.bot_app_id
          WIF_POOL                    = google_iam_workload_identity_pool.teams.workload_identity_pool_id
          WIF_PROVIDER                = google_iam_workload_identity_pool_provider.entra.workload_identity_pool_provider_id
          OAUTH_CONNECTION_NAME       = "entra-sso"
        }
        content {
          name  = env.key
          value = env.value
        }
      }

      env {
        name = "BOT_CLIENT_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.bot_client_secret.secret_id
            version = "latest"
          }
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }

  lifecycle {
    # gcp/teams_relay/deploy.sh rolls out new images and env updates.
    ignore_changes = [client, client_version, template[0].containers[0].image, template[0].containers[0].env]
  }

  depends_on = [google_secret_manager_secret_iam_member.relay_reads_bot_secret]
}

# --- Cloud Run: actions service --------------------------------------------------------------

resource "google_cloud_run_v2_service" "actions" {
  project             = var.project_id
  name                = "hotel-actions"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account                  = local.sa["sa-actions"]
    max_instance_request_concurrency = 20
    timeout                          = "120s"

    scaling {
      min_instance_count = 0
      max_instance_count = var.actions_max_instances
    }

    containers {
      image = var.placeholder_image

      resources {
        limits   = { cpu = "1", memory = "512Mi" }
        cpu_idle = true
      }

      dynamic "env" {
        for_each = {
          ACTIONS_PROJECT_ID             = var.project_id
          ACTIONS_OPERATIONS_DATASET     = var.datasets.operations
          ACTIONS_GUEST_SERVICES_DATASET = var.datasets.guest_services
          ACTIONS_BQ_LOCATION            = var.bigquery_location
          ACTIONS_EXPECTED_TENANT_ID     = var.entra_tenant_id
          ACTIONS_ALLOWED_CALLERS        = "${local.sa["sa-agent"]},${local.sa["sa-actions"]}"
          ACTIONS_TASKS_QUEUE            = "hotel-actions"
          ACTIONS_TASKS_LOCATION         = var.region
          ACTIONS_TASKS_INVOKER_SA       = local.sa["sa-actions"]
        }
        content {
          name  = env.key
          value = env.value
        }
      }

      env {
        name = "ACTIONS_CONFIRMATION_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.actions_confirmation_secret.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  lifecycle {
    # The actions deploy script sets the image and ACTIONS_AUDIENCE (the service's own URL).
    ignore_changes = [client, client_version, template[0].containers[0].image, template[0].containers[0].env]
  }

  depends_on = [google_secret_manager_secret_iam_member.actions_reads_confirmation_secret]
}

# Private service: only the agent and the Cloud Tasks callback (as sa-actions) may invoke it.
resource "google_cloud_run_v2_service_iam_member" "actions_invokers" {
  for_each = toset(["sa-agent", "sa-actions"])

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.actions.name
  role     = "roles/run.invoker"
  member   = google_service_account.workload[each.value].member
}

# --- Cloud Tasks: asynchronous action commits ------------------------------------------------

resource "google_cloud_tasks_queue" "actions" {
  project  = var.project_id
  name     = "hotel-actions"
  location = var.region

  rate_limits {
    max_dispatches_per_second = 5
    max_concurrent_dispatches = 5
  }

  retry_config {
    max_attempts  = 5
    min_backoff   = "5s"
    max_backoff   = "300s"
    max_doublings = 4
  }

  stackdriver_logging_config {
    sampling_ratio = 1.0
  }

  depends_on = [google_project_service.enabled]
}

resource "google_cloud_tasks_queue_iam_member" "actions_enqueue" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_tasks_queue.actions.name
  role     = "roles/cloudtasks.enqueuer"
  member   = google_service_account.workload["sa-actions"].member
}

# --- Cloud Scheduler: nightly aggregate refresh ----------------------------------------------

resource "google_cloud_scheduler_job" "refresh" {
  project     = var.project_id
  region      = var.region
  name        = "hotel-aggregate-refresh"
  description = "Rebuilds the curated aggregates by calling ${var.refresh_procedure} as sa-dataform"
  schedule    = var.refresh_schedule
  time_zone   = var.refresh_time_zone
  paused      = var.refresh_job_paused

  retry_config {
    retry_count = 2
  }

  http_target {
    http_method = "POST"
    uri         = "https://bigquery.googleapis.com/bigquery/v2/projects/${var.project_id}/jobs"
    headers     = { "Content-Type" = "application/json" }
    body = base64encode(jsonencode({
      jobReference = { projectId = var.project_id, location = var.bigquery_location }
      configuration = {
        query = {
          query        = "CALL `${var.project_id}.${var.refresh_procedure}`()"
          useLegacySql = false
        }
        labels = { app = "hotel-agent", job = "aggregate-refresh" }
      }
    }))

    oauth_token {
      service_account_email = local.sa["sa-dataform"]
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [google_project_service.enabled]
}
