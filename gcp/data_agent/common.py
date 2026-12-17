"""Shared configuration, endpoint and authentication helpers for the Conversational Analytics API."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GCP = ROOT / "gcp"
DEFAULT_AGENT_ID = "hotel-operations-data-agent"
API_VERSION = "v1"
SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
ATTRIBUTION = "agent-skills/1.0 (skill:bigquery-basics)"
PLACEHOLDER_PROJECT = "PROJECT_ID"


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Read gcp/config.json, falling back to the committed placeholder example."""
    for candidate in (path, GCP / "config.json", GCP / "config.example.json"):
        if candidate and candidate.exists():
            return json.loads(candidate.read_text(encoding="utf-8"))
    raise FileNotFoundError("gcp/config.json and gcp/config.example.json are missing")


def data_agent_location(config: dict[str, Any]) -> str:
    """API location. us-east4 is a documented regional endpoint; config may override it."""
    return (config.get("data_agent") or {}).get("location") or config.get("region") or "global"


def api_base(location: str) -> str:
    """Regional, multi-regional or global endpoint. The path location must match the endpoint."""
    if location == "global":
        return "https://geminidataanalytics.googleapis.com"
    if location in {"us", "eu"}:
        return f"https://geminidataanalytics.{location}.rep.googleapis.com"
    return f"https://geminidataanalytics-{location}.googleapis.com"


def parent(config: dict[str, Any]) -> str:
    return f"projects/{config['project_id']}/locations/{data_agent_location(config)}"


def agent_name(config: dict[str, Any], agent_id: str = DEFAULT_AGENT_ID) -> str:
    return f"{parent(config)}/dataAgents/{agent_id}"


def url(config: dict[str, Any], path: str) -> str:
    return f"{api_base(data_agent_location(config))}/{API_VERSION}/{path}"


def session():
    """An authorized requests session using Application Default Credentials."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=list(SCOPES))
    authorized = AuthorizedSession(credentials)
    authorized.headers["User-Agent"] = ATTRIBUTION
    return authorized
