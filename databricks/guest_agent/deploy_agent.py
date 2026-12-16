"""Log the Hotel guest-services agent to Unity Catalog and deploy it to a Model Serving endpoint."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import mlflow
import yaml
from databricks import agents
from databricks.sdk import WorkspaceClient

from smoke_agent import SMOKES, check_output

HERE = Path(__file__).parent
KNOWLEDGE_TOOL = "search_hotel_knowledge"
EXAMPLE = {"input": [{"role": "user", "content": SMOKES[KNOWLEDGE_TOOL]}]}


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
            code_paths=[str(HERE / "unity_gateway.py")],
            model_config=config,
            input_example=EXAMPLE,
            pip_requirements=["mlflow==3.18.0", "databricks-sdk==0.174.0", "openai==2.54.0", "httpx==0.29.0", "pyyaml==6.0.4"],
        )
    with TemporaryDirectory() as directory:
        output = Path(directory) / "prediction.json"
        mlflow.models.predict(model_uri=info.model_uri, input_data=EXAMPLE, output_path=str(output),
                              env_manager="local")
        check_output(json.loads(output.read_text(encoding="utf-8")), KNOWLEDGE_TOOL)
    print("Pre-deploy MLflow prediction passed", flush=True)
    version = mlflow.register_model(info.model_uri, args.model).version
    deployment = agents.deploy(
        args.model, version, endpoint_name=args.endpoint, scale_to_zero=True,
        environment_vars={
            "DATABRICKS_HOST": WorkspaceClient().config.host,
            "HOTEL_AGENT_CLIENT_ID": f"{{{{secrets/{args.secret_scope}/client_id}}}}",
            "HOTEL_AGENT_CLIENT_SECRET": f"{{{{secrets/{args.secret_scope}/client_secret}}}}",
        },
        tags={"project": "hotel", "analog_of": "Foundry hosted agent hotel-servicing-agent"},
    )
    print(args.model, version, deployment.endpoint_name)


if __name__ == "__main__":
    main()
