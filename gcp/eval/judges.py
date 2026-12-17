"""Pluggable LLM judges shared by the rubric and standard suites.

    azure:<deployment>    Azure OpenAI v1 chat completions on the Foundry resource (default
                          azure:gpt-5.4-mini, the judge the Foundry and Databricks runs used, so
                          the judge is held constant across platforms). Endpoint from
                          --azure-endpoint or AZURE_JUDGE_ENDPOINT; token from ``az account
                          get-access-token --resource https://cognitiveservices.azure.com``.
    vertex:<model>        Gemini on Vertex AI through google-genai (needs GCP billing).

Every judge returns parsed JSON constrained by a JSON schema.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Any, Protocol

DEFAULT_JUDGE = "azure:gpt-5.4-mini"


class Judge(Protocol):
    name: str

    def judge(self, system: str, user: str, schema: dict[str, Any], schema_name: str) -> dict[str, Any]: ...


class JudgeBlocked(RuntimeError):
    """The provider's content filter refused the judge prompt (recorded, not scored, as in Foundry)."""


class AzureOpenAIJudge:
    def __init__(self, deployment: str, endpoint: str | None = None, http=None, token_provider=None):
        self.name = f"azure:{deployment}"
        self.deployment = deployment
        self.endpoint = (endpoint or os.environ.get("AZURE_JUDGE_ENDPOINT") or "").rstrip("/")
        if not self.endpoint:
            raise ValueError("Set --azure-endpoint or AZURE_JUDGE_ENDPOINT (the Foundry resource URL) for azure: judges")
        self._token_provider = token_provider or self._az_token
        self._token: tuple[str, float] | None = None
        if http is None:
            import requests
            http = requests.Session()
        self.http = http

    @staticmethod
    def _az_token() -> str:
        return subprocess.check_output(["az", "account", "get-access-token", "--resource",
                                        "https://cognitiveservices.azure.com", "--query", "accessToken", "-o", "tsv"],
                                       text=True).strip()

    def token(self) -> str:
        if not self._token or time.time() - self._token[1] > 1800:
            self._token = (self._token_provider(), time.time())
        return self._token[0]

    def request_body(self, system: str, user: str, schema: dict[str, Any], schema_name: str) -> dict[str, Any]:
        return {
            "model": self.deployment,
            "max_completion_tokens": 8000,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": schema_name, "strict": True, "schema": schema}},
        }

    def judge(self, system: str, user: str, schema: dict[str, Any], schema_name: str) -> dict[str, Any]:
        for attempt in range(4):
            response = self.http.post(f"{self.endpoint}/openai/v1/chat/completions",
                                      headers={"Authorization": f"Bearer {self.token()}"},
                                      json=self.request_body(system, user, schema, schema_name), timeout=300)
            if response.status_code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(2 ** attempt * 5)
                continue
            break
        if response.status_code == 400 and "content_filter" in response.text:
            raise JudgeBlocked(response.text[:2000])
        if not response.ok:
            raise RuntimeError(f"judge {self.name} -> {response.status_code}: {response.text[:2000]}")
        choice = response.json()["choices"][0]
        if choice.get("finish_reason") != "stop":
            raise RuntimeError(f"Incomplete judgment: {choice.get('finish_reason')}")
        content = choice["message"]["content"]
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if part.get("type") == "text")
        return json.loads(content)


def _gemini_schema(schema: Any) -> Any:
    """Gemini's response_json_schema rejects `strict`-mode keywords like additionalProperties=False on some models."""
    if isinstance(schema, dict):
        return {k: _gemini_schema(v) for k, v in schema.items() if k != "additionalProperties"}
    if isinstance(schema, list):
        return [_gemini_schema(v) for v in schema]
    return schema


class VertexGeminiJudge:
    def __init__(self, model: str, project: str, location: str = "global"):
        from google import genai

        self.name = f"vertex:{model}"
        self.model = model
        self.client = genai.Client(vertexai=True, project=project, location=location)

    def judge(self, system: str, user: str, schema: dict[str, Any], schema_name: str) -> dict[str, Any]:
        from google.genai import types

        response = self.client.models.generate_content(
            model=self.model, contents=user,
            config=types.GenerateContentConfig(system_instruction=system, response_mime_type="application/json",
                                               response_json_schema=_gemini_schema(schema)))
        if not response.text:
            raise JudgeBlocked(str(response.prompt_feedback or response.candidates)[:2000])
        return json.loads(response.text)


def make_judge(spec: str, *, config: dict[str, Any] | None = None, azure_endpoint: str | None = None) -> Judge:
    kind, _, model = spec.partition(":")
    if kind == "azure":
        return AzureOpenAIJudge(model, azure_endpoint)
    if kind == "vertex":
        config = config or {}
        return VertexGeminiJudge(model, config["project_id"], os.environ.get("GCP_JUDGE_LOCATION", "global"))
    raise ValueError("Judge must be azure:<deployment> or vertex:<model>")
