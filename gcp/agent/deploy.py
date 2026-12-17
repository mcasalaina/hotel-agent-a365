"""Deploy the hotel guest agent to Vertex AI Agent Engine.

    gcp/.venv/bin/python gcp/agent/deploy.py --dry-run
    gcp/.venv/bin/python gcp/agent/deploy.py --staging-bucket gs://BUCKET \
        --service-account hotel-agent@PROJECT.iam.gserviceaccount.com [--agent-engine-id ID]

The staged tree (gcp/agent/build/stage) contains only the runtime packages and a
runtime_config.json without secrets. `extra_packages` are tarred relative to the staging
directory and extracted into the container's working directory, so the packages import as
`hotel_guest_agent`, `hotel_knowledge`, and `gcp.data_agent`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

AGENT_DIR = Path(__file__).resolve().parent
GCP_DIR = AGENT_DIR.parent
REPO_ROOT = GCP_DIR.parent
STAGE = AGENT_DIR / "build" / "stage"
DISPLAY_NAME = "hotel-guest-agent"
RUNTIME_CONFIG_KEYS = (
    "project_id", "region", "bigquery_location", "datasets", "model", "business_date",
    "data_agent", "knowledge", "actions", "model_armor",
)
DATA_AGENT_FILES = ("__init__.py", "chat.py", "common.py")


def load_config() -> dict[str, Any]:
    path = Path(os.environ.get("HOTEL_CONFIG_PATH") or GCP_DIR / "config.json")
    return json.loads(path.read_text(encoding="utf-8"))


def runtime_config(config: dict[str, Any]) -> dict[str, Any]:
    runtime = {key: config[key] for key in RUNTIME_CONFIG_KEYS if key in config}
    tenant = (config.get("teams") or {}).get("tenant_id")
    if tenant:
        runtime["teams"] = {"tenant_id": tenant}
    return runtime


def requirements() -> list[str]:
    lines = (AGENT_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def stage(config: dict[str, Any]) -> list[str]:
    if STAGE.exists():
        shutil.rmtree(STAGE)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "runtime_config.json")
    shutil.copytree(AGENT_DIR / "hotel_guest_agent", STAGE / "hotel_guest_agent", ignore=ignore)
    shutil.copytree(GCP_DIR / "knowledge" / "hotel_knowledge", STAGE / "hotel_knowledge", ignore=ignore)
    data_agent = STAGE / "gcp" / "data_agent"
    data_agent.mkdir(parents=True)
    for name in DATA_AGENT_FILES:
        shutil.copy2(GCP_DIR / "data_agent" / name, data_agent / name)
    (STAGE / "hotel_guest_agent" / "runtime_config.json").write_text(
        json.dumps(runtime_config(config), indent=2), encoding="utf-8"
    )
    return ["hotel_guest_agent", "hotel_knowledge", "gcp"]


def env_vars(args: argparse.Namespace) -> dict[str, str]:
    values = {
        "HOTEL_READ_ONLY_DEMO": "false" if args.enable_writes else "true",
        "HOTEL_ENABLE_WRITES": "true" if args.enable_writes else "false",
        "HOTEL_MODEL_ARMOR_ENABLED": "true" if args.model_armor_template else "false",
        "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY": "true",
        "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT": "false",
    }
    if args.actions_url:
        values["HOTEL_ACTIONS_URL"] = args.actions_url
    if args.model_armor_template:
        values["HOTEL_MODEL_ARMOR_TEMPLATE"] = args.model_armor_template
    if args.model_id:
        values["HOTEL_MODEL_ID"] = args.model_id
    return values


def deploy_config(args: argparse.Namespace, packages: list[str]) -> dict[str, Any]:
    config: dict[str, Any] = {
        "display_name": DISPLAY_NAME,
        "description": "Hotel guest-services ADK agent (Gemini, Agent Search, Conversational Analytics).",
        "requirements": requirements(),
        "extra_packages": packages,
        "env_vars": env_vars(args),
        "staging_bucket": args.staging_bucket,
        "min_instances": 1,
        "max_instances": 10,
    }
    if args.service_account:
        config["service_account"] = args.service_account
    return config


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="Stage files and print the config only.")
    parser.add_argument("--staging-bucket", default="gs://STAGING_BUCKET")
    parser.add_argument("--service-account")
    parser.add_argument("--agent-engine-id", help="Update this existing engine instead of creating one.")
    parser.add_argument("--enable-writes", action="store_true")
    parser.add_argument("--actions-url")
    parser.add_argument("--model-armor-template")
    parser.add_argument("--model-id")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.enable_writes and not args.actions_url:
        raise SystemExit("--enable-writes requires --actions-url")
    config = load_config()
    packages = stage(config)
    os.environ.setdefault("HOTEL_CONFIG_PATH", str(STAGE / "hotel_guest_agent" / "runtime_config.json"))
    for key, value in env_vars(args).items():
        os.environ[key] = value
    sys.path[:0] = [str(STAGE)]
    os.chdir(STAGE)
    from hotel_guest_agent.agent import build_app  # constructed locally to validate before upload

    app = build_app()
    tools = [getattr(t, "__name__", getattr(t, "name", str(t))) for t in app.root_agent.tools]
    summary = {
        "project": config["project_id"],
        "location": config["region"],
        "model": app.root_agent.model.model,
        "tools": tools,
        "agent_engine_id": args.agent_engine_id,
        "stage_dir": str(STAGE),
        "config": deploy_config(args, packages),
    }
    print(json.dumps(summary, indent=2))
    if args.dry_run:
        return 0

    import vertexai
    from vertexai.agent_engines import AdkApp

    client = vertexai.Client(project=config["project_id"], location=config["region"])
    adk_app = AdkApp(app=app, enable_tracing=True)
    if args.agent_engine_id:
        name = f"projects/{config['project_id']}/locations/{config['region']}/reasoningEngines/{args.agent_engine_id}"
        remote = client.agent_engines.update(name=name, agent=adk_app, config=deploy_config(args, packages))
    else:
        remote = client.agent_engines.create(agent=adk_app, config=deploy_config(args, packages))
    print(json.dumps({"resource_name": remote.api_resource.name}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
