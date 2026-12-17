"""Runtime settings for the hotel guest agent.

Values come from environment variables, falling back to a JSON config file
(HOTEL_CONFIG_PATH, a bundled runtime_config.json written by deploy.py, or gcp/config.json).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
RUNTIME_CONFIG = PACKAGE_DIR / "runtime_config.json"
REPO_CONFIG = PACKAGE_DIR.parents[2] / "gcp" / "config.json" if len(PACKAGE_DIR.parents) > 2 else None
DEFAULT_MODEL_ID = "gemini-4-hydrogen"
# Gemini 4 Hydrogen is served only from the global endpoint and the us/eu multi-regions,
# so the model location is independent of the Agent Engine region (us-east4).
DEFAULT_MODEL_LOCATION = "global"


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    value = raw.strip().lower()
    if value not in {"true", "false"}:
        raise ValueError(f"{name} must be exactly 'true' or 'false'")
    return value == "true"


def load_file_config() -> dict[str, Any]:
    candidates = [os.environ.get("HOTEL_CONFIG_PATH"), RUNTIME_CONFIG, REPO_CONFIG]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return json.loads(Path(candidate).read_text(encoding="utf-8"))
    return {}


@dataclass(frozen=True)
class AgentSettings:
    project_id: str
    region: str
    model_id: str
    model_location: str
    business_date: date | None
    read_only_demo: bool
    enable_writes: bool
    expected_tenant_id: str
    knowledge_serving_config: str
    knowledge_location: str
    actions_url: str
    actions_audience: str
    model_armor_enabled: bool
    model_armor_template: str
    model_armor_location: str
    data_agent_config: dict[str, Any] = field(default_factory=dict)

    @property
    def writes_enabled(self) -> bool:
        return self.enable_writes and not self.read_only_demo

    @classmethod
    def load(cls, overrides: dict[str, Any] | None = None) -> AgentSettings:
        cfg = load_file_config()
        env = os.environ
        project = env.get("HOTEL_PROJECT_ID") or env.get("GOOGLE_CLOUD_PROJECT") or cfg.get("project_id", "")
        region = env.get("HOTEL_REGION") or cfg.get("region", "us-east4")
        knowledge = cfg.get("knowledge") or {}
        knowledge_location = env.get("HOTEL_KNOWLEDGE_LOCATION") or knowledge.get("location", "global")
        engine = env.get("HOTEL_KNOWLEDGE_ENGINE_ID") or knowledge.get("engine_id", "hotel-knowledge-app")
        serving = env.get("HOTEL_KNOWLEDGE_SERVING_CONFIG") or (
            f"projects/{project}/locations/{knowledge_location}/collections/default_collection/"
            f"engines/{engine}/servingConfigs/default_search"
        )
        business = env.get("HOTEL_BUSINESS_DATE") or cfg.get("business_date")
        actions = cfg.get("actions") or {}
        armor = cfg.get("model_armor") or {}
        values: dict[str, Any] = dict(
            project_id=project,
            region=region,
            model_id=env.get("HOTEL_MODEL_ID") or cfg.get("model") or DEFAULT_MODEL_ID,
            model_location=env.get("HOTEL_MODEL_LOCATION") or DEFAULT_MODEL_LOCATION,
            business_date=date.fromisoformat(business) if business else None,
            read_only_demo=_bool_env("HOTEL_READ_ONLY_DEMO", True),
            enable_writes=_bool_env("HOTEL_ENABLE_WRITES", False),
            expected_tenant_id=env.get("HOTEL_EXPECTED_TENANT_ID") or (cfg.get("teams") or {}).get("tenant_id", ""),
            knowledge_serving_config=serving,
            knowledge_location=knowledge_location,
            actions_url=env.get("HOTEL_ACTIONS_URL") or actions.get("url", ""),
            actions_audience=env.get("HOTEL_ACTIONS_AUDIENCE") or actions.get("audience", "")
            or env.get("HOTEL_ACTIONS_URL") or actions.get("url", ""),
            model_armor_enabled=_bool_env("HOTEL_MODEL_ARMOR_ENABLED", bool(armor.get("enabled", False))),
            model_armor_template=env.get("HOTEL_MODEL_ARMOR_TEMPLATE") or armor.get("template", ""),
            model_armor_location=env.get("HOTEL_MODEL_ARMOR_LOCATION") or armor.get("location", region),
            data_agent_config=cfg,
        )
        values.update(overrides or {})
        settings = cls(**values)
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.writes_enabled and not (self.actions_url and self.expected_tenant_id):
            raise ValueError("HOTEL_ENABLE_WRITES requires HOTEL_ACTIONS_URL and an expected tenant ID.")
        if self.model_armor_enabled and not self.model_armor_template:
            raise ValueError("HOTEL_MODEL_ARMOR_ENABLED requires HOTEL_MODEL_ARMOR_TEMPLATE.")
