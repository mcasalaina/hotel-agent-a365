variable "billing_account_id" {
  description = "Billing account ID (XXXXXX-XXXXXX-XXXXXX) that pays for the project."
  type        = string

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account_id))
    error_message = "billing_account_id must look like 012345-6789AB-CDEF01."
  }
}

variable "project_id" {
  description = "Project that owns the notification channels."
  type        = string
}

variable "project_number" {
  description = "Project number the budget is scoped to."
  type        = string
}

variable "amount" {
  description = "Monthly budget amount."
  type        = number
}

variable "currency" {
  description = "Currency of the billing account."
  type        = string
  default     = "USD"
}

variable "thresholds" {
  description = "Alert thresholds as fractions of the budget."
  type        = list(number)
  default     = [0.5, 0.8, 1.0]
}

variable "alert_emails" {
  description = "Email addresses notified at each threshold (in addition to billing admins)."
  type        = list(string)
  default     = []
}
