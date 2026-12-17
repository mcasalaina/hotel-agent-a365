"""Create or update the hotel Conversational Analytics data agent (idempotent).

    python -m gcp.data_agent.deploy --dry-run        # print the requests; no credentials needed
    python -m gcp.data_agent.deploy                  # GET, then createSync or updateSync

Uses Application Default Credentials. Before the first real run, billing must be enabled and
geminidataanalytics.googleapis.com, cloudaicompanion.googleapis.com and bigquery.googleapis.com
must be enabled (see README.md). The live BigQuery schema of every referenced table is read so
the agent only references objects that exist; pass --offline-schema to skip introspection.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from gcp.data_agent import build_agent
from gcp.data_agent.common import (DEFAULT_AGENT_ID, agent_name, load_config, parent, session, url)

UPDATE_MASK = "displayName,description,labels,dataAnalyticsAgent"


def requests_for(config: dict[str, Any], spec: dict[str, Any], agent_id: str = DEFAULT_AGENT_ID) -> dict[str, dict]:
    """The three requests deploy may send: existence check, create, update."""
    name = agent_name(config, agent_id)
    return {
        "get": {"method": "GET", "url": url(config, name)},
        "create": {"method": "POST", "url": url(config, f"{parent(config)}/dataAgents:createSync"),
                   "params": {"dataAgentId": agent_id}, "json": spec},
        "update": {"method": "PATCH", "url": url(config, f"{name}:updateSync"),
                   "params": {"updateMask": UPDATE_MASK}, "json": {"name": name, **spec}},
    }


def live_schemas(config: dict[str, Any], spec: dict[str, Any]) -> tuple[dict[str, list[dict]], list[str]]:
    """Read every referenced table's schema from BigQuery. Returns (schemas, missing tables)."""
    from google.api_core.exceptions import NotFound
    from google.cloud import bigquery

    client = bigquery.Client(project=config["project_id"], location=config.get("bigquery_location"))
    schemas, missing = {}, []
    for ref in spec["dataAnalyticsAgent"]["publishedContext"]["datasourceReferences"]["bq"]["tableReferences"]:
        key = f"{ref['datasetId']}.{ref['tableId']}"
        try:
            table = client.get_table(f"{config['project_id']}.{key}")
        except NotFound:
            missing.append(key)
            continue
        schemas[key] = [{"name": f.name, "type": f.field_type, "mode": f.mode or "NULLABLE"}
                        for f in table.schema]
    return schemas, missing


def graph_exists(config: dict[str, Any]) -> bool:
    from google.cloud import bigquery

    client = bigquery.Client(project=config["project_id"], location=config.get("bigquery_location"))
    dataset = config["datasets"].get("semantic", "hotel_semantic")
    try:
        client.query(f"SELECT 1 FROM GRAPH_TABLE(`{config['project_id']}.{dataset}.{config['graph']}` "
                     "MATCH (n) RETURN 1 AS one LIMIT 1)", job_config=bigquery.QueryJobConfig(dry_run=True))
        return True
    except Exception:
        return False


def deploy(config: dict[str, Any], spec: dict[str, Any], agent_id: str = DEFAULT_AGENT_ID, http=None) -> dict:
    http = http or session()
    reqs = requests_for(config, spec, agent_id)
    existing = http.get(reqs["get"]["url"])
    if existing.status_code == 404:
        action = "create"
    elif existing.ok:
        action = "update"
    else:
        raise RuntimeError(f"GET {reqs['get']['url']} -> {existing.status_code}: {existing.text[:2000]}")
    req = reqs[action]
    response = http.request(req["method"], req["url"], params=req["params"], json=req["json"])
    if not response.ok:
        raise RuntimeError(f"{req['method']} {req['url']} -> {response.status_code}: {response.text[:4000]}")
    return {"action": action, "name": agent_name(config, agent_id), "response": response.json()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent-id", default=DEFAULT_AGENT_ID)
    parser.add_argument("--dry-run", action="store_true", help="Print the requests without sending them")
    parser.add_argument("--offline-schema", action="store_true",
                        help="Use the offline column lists instead of reading BigQuery table schemas")
    parser.add_argument("--allow-missing", action="store_true",
                        help="Drop tables that do not exist yet instead of failing")
    parser.add_argument("--graph", choices=("auto", "yes", "no"), default="auto",
                        help="Attach the hotel_graph property graph reference (auto: only if it exists)")
    args = parser.parse_args(argv)

    config = load_config()
    spec = build_agent.build(config)
    schemas, missing, use_graph = None, [], args.graph == "yes"
    if not args.dry_run:
        if not args.offline_schema:
            schemas, missing = live_schemas(config, spec)
            if missing and not args.allow_missing:
                print(json.dumps({"error": "referenced BigQuery objects are missing", "missing": missing}),
                      file=sys.stderr)
                return 2
        use_graph = use_graph or (args.graph == "auto" and graph_exists(config))
    spec = build_agent.build(config, live_schemas=schemas, graph=config["graph"] if use_graph else None)
    refs = spec["dataAnalyticsAgent"]["publishedContext"]["datasourceReferences"]["bq"]
    refs["tableReferences"] = [r for r in refs["tableReferences"]
                               if f"{r['datasetId']}.{r['tableId']}" not in missing]

    if args.dry_run:
        print(json.dumps({"note": "GET first; POST createSync on 404, otherwise PATCH updateSync.",
                          "requests": requests_for(config, spec, args.agent_id)}, indent=2))
        return 0
    print(json.dumps(deploy(config, spec, args.agent_id), indent=2)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
