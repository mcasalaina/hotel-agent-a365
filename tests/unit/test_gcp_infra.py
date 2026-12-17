"""Static checks of the Google Cloud Terraform in gcp/infra (no cloud access)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

INFRA = Path(__file__).resolve().parents[2] / "gcp" / "infra"


def _tf_sources() -> dict[str, str]:
    return {str(p.relative_to(INFRA)): p.read_text() for p in INFRA.rglob("*.tf") if ".terraform" not in p.parts}


def test_imports_cover_existing_resources():
    imports = (INFRA / "imports.tf").read_text()
    for key in ("operations", "guest_services", "test_operations", "test_guest_services"):
        assert f'google_bigquery_dataset.hotel["{key}"]' in imports
    assert 'google_bigquery_dataset.hotel["semantic"]' not in imports
    assert "google_iam_workload_identity_pool.teams" in imports
    assert "var.wif_provider_exists" in imports


def test_no_hardcoded_identifiers():
    guid = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
    project_number = re.compile(r"\b\d{12}\b")
    files = _tf_sources()
    files["terraform.tfvars.example"] = (INFRA / "terraform.tfvars.example").read_text()
    config = INFRA.parent / "config.json"
    project_id = json.loads(config.read_text()).get("project_id") if config.exists() else None
    for name, text in files.items():
        assert not guid.search(text), name
        assert not project_number.search(text), name
        if project_id:
            assert project_id not in text, name


def test_budget_alerts_and_optional_module():
    budget = (INFRA / "modules" / "budget" / "variables.tf").read_text()
    assert re.search(r"default\s*=\s*\[0\.5,\s*0\.8,\s*1\.0\]", budget)
    assert 'count  = var.billing_account_id == "" ? 0 : 1' in (INFRA / "budget.tf").read_text()


def test_relay_is_public_without_allusers_and_scales_to_zero():
    runtime = (INFRA / "runtime.tf").read_text()
    assert "allUsers" not in "".join(_tf_sources().values())
    assert "invoker_iam_disabled = true" in runtime
    assert "min_instance_count = 0" in runtime
    assert "max_instance_count = var.relay_max_instances" in runtime


def test_no_project_wide_data_or_secret_roles():
    text = "".join(_tf_sources().values())
    project_roles = re.findall(r'"(roles/[a-zA-Z.]+)"', (INFRA / "service_accounts.tf").read_text().split("dataset_grants")[0])
    for role in project_roles:
        assert role not in {"roles/bigquery.dataEditor", "roles/bigquery.dataViewer", "roles/secretmanager.secretAccessor"}
    assert 'resource "google_project_iam_member" "secret' not in text


@pytest.mark.skipif(shutil.which("terraform") is None, reason="terraform not installed")
def test_terraform_fmt_and_validate():
    fmt = subprocess.run(["terraform", "fmt", "-check", "-recursive"], cwd=INFRA, capture_output=True, text=True)
    assert fmt.returncode == 0, fmt.stdout + fmt.stderr
    init = subprocess.run(
        ["terraform", "init", "-backend=false", "-input=false", "-no-color"],
        cwd=INFRA, capture_output=True, text=True, timeout=600,
    )
    if init.returncode != 0:
        pytest.skip("terraform init failed (no provider access): " + init.stderr[-300:])
    validate = subprocess.run(["terraform", "validate", "-no-color"], cwd=INFRA, capture_output=True, text=True)
    assert validate.returncode == 0, validate.stdout + validate.stderr
