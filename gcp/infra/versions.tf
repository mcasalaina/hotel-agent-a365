terraform {
  required_version = ">= 1.7"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.30, < 8.0"
    }
  }

  # Local state by default. For shared use, add a GCS backend once billing is on, e.g.
  #   backend "gcs" { bucket = "<project>-tfstate" prefix = "hotel/infra" }
}

provider "google" {
  project = var.project_id
  region  = var.region

  # Billing Budgets and some IAM APIs need a quota project when called with user credentials.
  billing_project       = var.project_id
  user_project_override = true
}
