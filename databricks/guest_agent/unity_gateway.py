"""OpenAI-compatible Unity Gateway transport using refreshable Databricks credentials."""

import json

from databricks.sdk import WorkspaceClient
from openai import OpenAI


def gateway_client(workspace: WorkspaceClient, component: str, **kwargs) -> OpenAI:
    def token() -> str:
        return workspace.config.authenticate()["Authorization"].removeprefix("Bearer ")

    return OpenAI(
        base_url=f"{workspace.config.host.rstrip('/')}/ai-gateway/mlflow/v1",
        api_key=token,
        default_headers={
            "Databricks-Ai-Gateway-Request-Tags": json.dumps({"project": "hotel", "component": component}),
        },
        **kwargs,
    )
