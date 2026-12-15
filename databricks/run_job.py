"""Run a Databricks job on demand, wait for it, and print the notebook output."""

import argparse
import json
import time

from workspace import Workspace


def run(workspace: Workspace, job_id: int, params: dict | None = None, timeout: int = 3600) -> dict:
    body = {"job_id": job_id}
    if params:
        body["job_parameters"] = params
    run_id = workspace.request("POST", "/api/2.2/jobs/run-now", body)["run_id"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            state = workspace.request("GET", f"/api/2.2/jobs/runs/get?run_id={run_id}")
        except OSError:
            # A dropped connection while polling doesn't affect the run; poll again.
            time.sleep(15)
            continue
        if state["state"]["life_cycle_state"] in {"TERMINATED", "SKIPPED", "INTERNAL_ERROR"}:
            break
        time.sleep(15)
    else:
        raise TimeoutError(f"Run {run_id} still running.")
    task_run = state["tasks"][0]["run_id"]
    output = workspace.request("GET", f"/api/2.2/jobs/runs/get-output?run_id={task_run}")
    return {
        "run_id": run_id,
        "result": state["state"].get("result_state"),
        "message": state["state"].get("state_message"),
        "error": output.get("error"),
        "output": output.get("notebook_output", {}).get("result"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("subscription")
    parser.add_argument("job_id", type=int)
    parser.add_argument("--param", action="append", default=[], help="Job parameter as name=value.")
    args = parser.parse_args()
    params = dict(item.split("=", 1) for item in args.param)
    print(json.dumps(run(Workspace(args.host, args.subscription), args.job_id, params), indent=2))


if __name__ == "__main__":
    main()
