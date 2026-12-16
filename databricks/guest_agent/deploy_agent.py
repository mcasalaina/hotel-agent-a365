"""Log the Hotel guest-services agent to Unity Catalog and deploy it to a Model Serving endpoint."""

import argparse
import os
from pathlib import Path

import mlflow
import yaml
from databricks import agents

HERE = Path(__file__).parent
EXAMPLE = {"input": [{"role": "user", "content": "What time does the pool close at Hotel Scottsdale Sonoran Resort?"}]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="hotel_databricks_eastus2.hotel_guest_services.hotel_servicing_agent")
    parser.add_argument("--endpoint", default="hotel-guest-services-agent")
    parser.add_argument("--experiment", default="/Shared/Hotel/hotel-guest-services-agent")
    parser.add_argument("--secret-scope", default="hotel-agent")
    args = parser.parse_args()
    config = {**yaml.safe_load((HERE / "agent_config.yaml").read_text(encoding="utf-8")),
              "instructions": (HERE / "agent-instructions.md").read_text(encoding="utf-8")}
    mlflow.set_tracking_uri("databricks")
    mlflow.set_registry_uri("databricks-uc")
    mlflow.set_experiment(args.experiment)
    with mlflow.start_run(run_name="hotel-guest-services-agent"):
        info = mlflow.pyfunc.log_model(
            name="agent",
            python_model=str(HERE / "agent.py"),
            model_config=config,
            input_example=EXAMPLE,
            pip_requirements=["mlflow==3.18.0", "databricks-sdk==0.174.0", "openai==2.54.0", "httpx==0.29.0", "pyyaml==6.0.4"],
            registered_model_name=args.model,
        )
    version = info.registered_model_version
    deployment = agents.deploy(
        args.model, version, endpoint_name=args.endpoint, scale_to_zero=True,
        environment_vars={
            "DATABRICKS_HOST": os.environ["DATABRICKS_HOST"],
            "HOTEL_AGENT_CLIENT_ID": f"{{{{secrets/{args.secret_scope}/client_id}}}}",
            "HOTEL_AGENT_CLIENT_SECRET": f"{{{{secrets/{args.secret_scope}/client_secret}}}}",
        },
        tags={"project": "hotel", "analog_of": "Foundry hosted agent hotel-servicing-agent"},
    )
    print(args.model, version, deployment.endpoint_name)


if __name__ == "__main__":
    main()
