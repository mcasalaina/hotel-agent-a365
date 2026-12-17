"""Settings for the Teams relay, read from environment variables set by deploy.sh."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class RelaySettings:
    project_id: str
    project_number: str
    location: str
    agent_engine_id: str
    tenant_id: str
    bot_app_id: str
    wif_pool: str = "teams-entra"
    wif_provider: str = "entra-oidc"
    auth_handler: str = "entra"
    # Optional: impersonate this service account with the federated token instead of calling
    # Agent Engine with the federated principal directly.
    invoker_service_account: str = ""
    agent_timeout_seconds: float = 120.0

    @property
    def sts_audience(self) -> str:
        return (
            f"//iam.googleapis.com/projects/{self.project_number}/locations/global/"
            f"workloadIdentityPools/{self.wif_pool}/providers/{self.wif_provider}"
        )

    @property
    def principal_prefix(self) -> str:
        return (
            f"principal://iam.googleapis.com/projects/{self.project_number}/locations/global/"
            f"workloadIdentityPools/{self.wif_pool}/subject/"
        )

    @property
    def agent_engine_resource(self) -> str:
        engine = self.agent_engine_id
        if engine.startswith("projects/"):
            return engine
        return f"projects/{self.project_id}/locations/{self.location}/reasoningEngines/{engine}"

    @property
    def agent_engine_url(self) -> str:
        return f"https://{self.location}-aiplatform.googleapis.com/v1/{self.agent_engine_resource}"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "RelaySettings":
        def need(name: str) -> str:
            value = env.get(name, "").strip()
            if not value:
                raise ValueError(f"Missing required setting {name}")
            return value

        return cls(
            project_id=need("GOOGLE_CLOUD_PROJECT"),
            project_number=need("GOOGLE_CLOUD_PROJECT_NUMBER"),
            location=env.get("GOOGLE_CLOUD_LOCATION", "us-east4"),
            agent_engine_id=need("AGENT_ENGINE_ID"),
            tenant_id=need("ENTRA_TENANT_ID"),
            bot_app_id=need("BOT_APP_ID"),
            wif_pool=env.get("WIF_POOL", "teams-entra"),
            wif_provider=env.get("WIF_PROVIDER", "entra-oidc"),
            auth_handler=env.get("AUTH_HANDLER", "entra"),
            invoker_service_account=env.get("INVOKER_SERVICE_ACCOUNT", ""),
            agent_timeout_seconds=float(env.get("AGENT_TIMEOUT_SECONDS", "120")),
        )
