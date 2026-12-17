variable "project_id" {
  description = "Google Cloud project ID."
  type        = string
}

variable "project_number" {
  description = "Google Cloud project number (used in WIF principal names and service agents)."
  type        = string
}

variable "region" {
  description = "Region for Cloud Run, Artifact Registry, Cloud Tasks, Cloud Scheduler and Agent Engine."
  type        = string
  default     = "us-east4"
}

variable "bigquery_location" {
  description = "BigQuery dataset and reservation location."
  type        = string
  default     = "us-east4"
}

variable "entra_tenant_id" {
  description = "Microsoft Entra tenant whose users may reach the agent through Teams."
  type        = string
}

variable "bot_app_id" {
  description = "Entra app (client) ID of the Teams bot. It is the allowed audience of the WIF provider."
  type        = string
}

variable "datasets" {
  description = "BigQuery dataset IDs by role."
  type = object({
    operations          = string
    guest_services      = string
    semantic            = string
    test_operations     = string
    test_guest_services = string
  })
  default = {
    operations          = "hotel_operations"
    guest_services      = "hotel_guest_services"
    semantic            = "hotel_semantic"
    test_operations     = "hotel_test_operations"
    test_guest_services = "hotel_test_guest_services"
  }
}

variable "enable_reservation" {
  description = "Create the BigQuery Enterprise reservation and assign the project's query jobs to it."
  type        = bool
  default     = true
}

variable "reservation_max_slots" {
  description = "Autoscale ceiling of the Enterprise reservation (multiple of 50). Baseline is 0."
  type        = number
  default     = 50

  validation {
    condition     = var.reservation_max_slots >= 50 && var.reservation_max_slots % 50 == 0
    error_message = "reservation_max_slots must be a positive multiple of 50."
  }
}

variable "relay_max_instances" {
  description = "Maximum Cloud Run instances of the Teams relay."
  type        = number
  default     = 3
}

variable "actions_max_instances" {
  description = "Maximum Cloud Run instances of the actions service."
  type        = number
  default     = 3
}

variable "placeholder_image" {
  description = "Image used until the deploy scripts push real images (Terraform ignores later image changes)."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "agent_engine_id" {
  description = "Agent Engine (reasoning engine) ID of the ADK agent, once deployed. Empty until then."
  type        = string
  default     = ""
}

variable "refresh_schedule" {
  description = "Cron schedule (in refresh_time_zone) for the aggregate refresh job."
  type        = string
  default     = "15 3 * * *"
}

variable "refresh_time_zone" {
  description = "Time zone of the refresh schedule."
  type        = string
  default     = "America/New_York"
}

variable "refresh_procedure" {
  description = "Stored procedure the refresh job CALLs, as dataset.procedure."
  type        = string
  default     = "hotel_guest_services.refresh_aggregates"
}

variable "refresh_job_paused" {
  description = "Keep the refresh job paused until the refresh procedure exists."
  type        = bool
  default     = true
}

variable "log_retention_days" {
  description = "Retention of the _Default log bucket."
  type        = number
  default     = 30
}

variable "billing_account_id" {
  description = "Billing account ID for the budget. Leave empty to skip the budget module."
  type        = string
  default     = ""
}

variable "budget_amount" {
  description = "Monthly budget in budget_currency."
  type        = number
  default     = 100
}

variable "budget_currency" {
  description = "Currency of the billing account."
  type        = string
  default     = "USD"
}

variable "budget_alert_emails" {
  description = "Email addresses that receive the 50/80/100% budget alerts."
  type        = list(string)
  default     = []
}

variable "wif_provider_exists" {
  description = "True once gcp/teams/create_wif.sh created the entra-oidc provider, so Terraform imports it."
  type        = bool
  default     = false
}
