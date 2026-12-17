"""Cloud Tasks enqueue path for asynchronous commits.

The task targets this service's /v1/tasks/execute endpoint with an OIDC token minted for
the configured invoker service account, so the async path is authenticated by the same
CallerPolicy as synchronous calls. The original end-user headers and confirmation token
travel in the task body and are re-verified on execution.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TaskQueueConfig:
    project: str
    location: str
    queue: str
    target_url: str
    invoker_service_account: str
    audience: str


def build_task(config: TaskQueueConfig, body: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Returns a tasks_v2.Task-compatible dict. task_id dedupes repeated enqueues."""
    from google.cloud import tasks_v2

    parent = tasks_v2.CloudTasksClient.queue_path(config.project, config.location, config.queue)
    return {
        "name": f"{parent}/tasks/{task_id}",
        "http_request": {
            "http_method": tasks_v2.HttpMethod.POST,
            "url": config.target_url,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body, sort_keys=True, default=str).encode(),
            "oidc_token": {
                "service_account_email": config.invoker_service_account,
                "audience": config.audience,
            },
        },
    }


class CloudTasksEnqueuer:
    def __init__(self, config: TaskQueueConfig, client: Any | None = None) -> None:
        from google.cloud import tasks_v2

        self.config = config
        self.client = client or tasks_v2.CloudTasksClient()

    def enqueue(self, body: dict[str, Any], task_id: str) -> str:
        from google.api_core.exceptions import AlreadyExists

        task = build_task(self.config, body, task_id)
        parent = task["name"].rsplit("/tasks/", 1)[0]
        try:
            created = self.client.create_task(parent=parent, task=task)
            return created.name
        except AlreadyExists:
            return task["name"]
