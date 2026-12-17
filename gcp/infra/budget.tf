module "budget" {
  source = "./modules/budget"
  count  = var.billing_account_id == "" ? 0 : 1

  billing_account_id = var.billing_account_id
  project_id         = var.project_id
  project_number     = var.project_number
  amount             = var.budget_amount
  currency           = var.budget_currency
  alert_emails       = var.budget_alert_emails
}
