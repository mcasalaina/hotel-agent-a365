"""Provision hotel-scoped Unity Gateway services with the Databricks CLI."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

QWEN = "system.ai.databricks-qwen35-122b-a10b"
SERVICES = {
    "hotel-agent-qwen": (QWEN, 60, 200_000),
    "hotel-knowledge-gte": ("system.ai.gte_large_en_v1_5", 60, 100_000),
    "hotel-eval-qwen": (QWEN, 30, 200_000),
    "hotel-eval-gpt-oss": ("system.ai.gpt-oss-120b", 30, 200_000),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--schema", required=True, help="Existing catalog.schema for model services")
    parser.add_argument("--agent-principal", required=True, help="Agent service principal application ID")
    parser.add_argument("--payload-schema", help="Restricted, existing catalog.schema for agent payloads")
    args = parser.parse_args()
    catalog, _ = args.schema.split(".", 1)

    def cli(*command, absent=None):
        argv = ["databricks", *command, "--profile", args.profile, "-o", "json"]
        result = subprocess.run(argv, capture_output=True, text=True, check=False)
        if result.returncode:
            if absent and result.stderr.strip() == f"Error: {absent}":
                return None
            raise SystemExit(result.stderr.strip() or f"Databricks CLI failed: {' '.join(command[:2])}")
        return json.loads(result.stdout) if result.stdout.strip() else {}

    with TemporaryDirectory() as directory:
        payload = Path(directory) / "request.json"

        def mutate(*command, body):
            payload.write_text(json.dumps(body), encoding="utf-8")
            return cli(*command, "--json", f"@{payload}")

        def grant(kind, name, privilege):
            existing = cli("grants", "get", kind, name).get("privilege_assignments", [])
            if any(row["principal"] == args.agent_principal and privilege in row["privileges"]
                   for row in existing):
                return
            mutate("grants", "update", kind, name, body={
                "changes": [{"principal": args.agent_principal, "add": [privilege]}],
            })

        for service, (model, requests, tokens) in SERVICES.items():
            name = f"{args.schema}.{service}"
            resource = f"model-services/{name}"
            config = {
                "routing": {"destinations": [{
                    "name": "primary",
                    "destination_type": "DESTINATION_TYPE_PAY_PER_TOKEN_FOUNDATION_MODEL",
                    "pay_per_token_config": {"model": f"models/{model}"},
                }]},
                "rate_limits": [{
                    "key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE",
                    "requests": requests, "tokens": tokens,
                }],
            }
            if service == "hotel-agent-qwen" and args.payload_schema:
                config["inference_table"] = {
                    "parent": f"schemas/{args.payload_schema}", "table_name_prefix": "hotel_agent_qwen",
                }
            live = cli("ai-gateway", "get-model-service", resource, absent="Resource not found")
            if live is None:
                live = mutate("ai-gateway", "create-model-service", f"schemas/{args.schema}", service,
                              body={"comment": "Hotel Unity Gateway", "config": config})
            actual = live["config"]
            primary = actual["routing"]["destinations"]
            if (len(primary) != 1 or primary[0].get("pay_per_token_config") != {"model": f"models/{model}"}
                    or actual["routing"].get("fallback", {}).get("destinations")
                    or actual.get("rate_limits") != config["rate_limits"]):
                raise SystemExit(f"{resource} differs from the intended single-model route or limits; review before updating.")
            if args.payload_schema and service == "hotel-agent-qwen":
                expected = config["inference_table"]
                logging = actual.get("inference_table")
                if logging is None:
                    cli_args = ["--etag", live["etag"]] if live.get("etag") else []
                    mutate("ai-gateway", "update-model-service", resource, "config.inference_table",
                           *cli_args, body={"config": {"inference_table": expected}})
                elif any(logging.get(key) != value for key, value in expected.items()):
                    raise SystemExit(f"{resource} already logs to a different location; review before updating.")
            print(resource, flush=True)

        grant("catalog", catalog, "USE_CATALOG")
        grant("schema", args.schema, "USE_SCHEMA")
        for service in ("hotel-agent-qwen", "hotel-knowledge-gte"):
            grant("model_service", f"{args.schema}.{service}", "EXECUTE")


if __name__ == "__main__":
    main()
