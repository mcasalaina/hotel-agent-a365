"""Verify the guest agent's read-only knowledge and Genie paths."""

import argparse
import json
import re

from databricks.sdk import WorkspaceClient
from databricks.sdk.config import Config

SMOKES = {
    "search_hotel_knowledge": "What time does the pool close at Hotel Scottsdale Sonoran Resort?",
    "query_hotel_operations_data": "How many rooms does Hotel Scottsdale Sonoran Resort have? Read only.",
}
EXPECTED_ANSWERS = {
    "search_hotel_knowledge": r"\b(?:21:00|9(?::00)?\s*p\.?m\.?)\b",
    "query_hotel_operations_data": r"\b154\b",
}


def check_output(response: dict, expected_tool: str) -> None:
    items = response["output"]
    calls = {item["call_id"] for item in items if item["type"] == "function_call"
             and item["name"] == expected_tool}
    for item in items:
        if item["type"] == "function_call" and item["name"] == "manage_reservation":
            raise RuntimeError("Unexpected write tool in a read-only smoke check")
        if item["type"] == "function_call_output" and item["call_id"] in calls:
            output = item["output"].strip()
            if not output or output.startswith(("Error:", "No data was returned.")):
                raise RuntimeError(f"{expected_tool} did not return data: {output[:240]}")
            if expected_tool == "search_hotel_knowledge" and not json.loads(output)["documents"]:
                raise RuntimeError("Knowledge lookup returned no documents")
    if not any(item["type"] == "function_call_output" and item["call_id"] in calls for item in items):
        raise RuntimeError(f"No {expected_tool} result")
    answer = " ".join(part.get("text", "") for item in items if item["type"] == "message"
                      for part in item["content"])
    if not re.search(EXPECTED_ANSWERS[expected_tool], answer, re.IGNORECASE):
        raise RuntimeError(f"Final answer after {expected_tool} did not match the Scottsdale demo fixture")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="hotel-guest-services-agent")
    parser.add_argument("--expected-version", required=True)
    args = parser.parse_args()
    workspace = WorkspaceClient(config=Config(http_timeout_seconds=360))
    endpoint = workspace.serving_endpoints.get(args.endpoint)
    if endpoint.state.ready.value != "READY" or endpoint.state.config_update.value != "NOT_UPDATING":
        raise RuntimeError(f"{args.endpoint} is not ready on a stable configuration")
    active = {route.served_entity_name for route in endpoint.config.traffic_config.routes if route.traffic_percentage}
    versions = {entity.entity_version for entity in endpoint.config.served_entities if entity.name in active}
    if len(active) != 1 or versions != {args.expected_version}:
        raise RuntimeError(f"{args.endpoint} is not routing 100% to version {args.expected_version}: {versions}")
    for tool, prompt in SMOKES.items():
        response = workspace.api_client.do(
            "POST", f"/serving-endpoints/{args.endpoint}/invocations",
            body={"input": [{"role": "user", "content": prompt}]})
        check_output(response, tool)
        print(f"PASS {tool}", flush=True)


if __name__ == "__main__":
    main()
