"""FastAPI service exposing the four typed hotel write actions.

POST /v1/actions/{action_type}:prepare  -> validates + authorizes, returns a confirmation token
POST /v1/actions/{action_type}:commit   -> verifies token, runs the BigQuery transaction (or enqueues)
POST /v1/tasks/execute                  -> Cloud Tasks target; same verification as commit
GET  /healthz
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from hotel_actions.authz import (
    AuthorizationError,
    CallerPolicy,
    ConfirmationTokens,
    EndUser,
    actor_for,
    authorize_end_user,
)
from hotel_actions.executor import ActionFailed, BigQueryRunner, Executor
from hotel_actions.models import REQUEST_MODELS
from hotel_actions.sql_builder import Datasets, build_plan
from hotel_actions.tasks import CloudTasksEnqueuer, TaskQueueConfig

USER_HEADERS = (
    "x-hotel-user-upn",
    "x-hotel-tenant-id",
    "x-hotel-user-scopes",
    "x-hotel-authorized-guest-ids",
)


class CommitBody(BaseModel):
    request: dict[str, Any]
    confirmation_token: str = Field(min_length=10)
    mode: str = Field(default="sync", pattern="^(sync|async)$")


class TaskBody(BaseModel):
    action_type: str
    request: dict[str, Any]
    confirmation_token: str
    user_headers: dict[str, str]
    request_id: str


@dataclass
class ServiceDeps:
    caller_policy: CallerPolicy
    tokens: ConfirmationTokens
    executor: Executor
    datasets: Datasets
    expected_tenant: str
    enqueuer: CloudTasksEnqueuer | None = None


def _parse(action_type: str, raw: dict[str, Any]) -> Any:
    model = REQUEST_MODELS.get(action_type)
    if model is None:
        raise HTTPException(404, f"Unknown action type {action_type!r}.")
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from exc


def create_app(deps: ServiceDeps) -> FastAPI:
    app = FastAPI(title="Hotel actions service", version="1.0.0")

    @app.exception_handler(AuthorizationError)
    async def _authz_error(_: Request, exc: AuthorizationError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)

    @app.exception_handler(ActionFailed)
    async def _action_error(_: Request, exc: ActionFailed) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)

    def authorize(http: Request, action_type: str, request: Any, headers: dict[str, str] | None = None) -> tuple[str, EndUser]:
        caller = deps.caller_policy.authenticate(http.headers.get("authorization"))
        user = EndUser.from_headers(headers if headers is not None else {k: http.headers.get(k, "") for k in USER_HEADERS})
        authorize_end_user(user, action_type, request.guest_id, deps.expected_tenant)
        return caller, user

    def run(request: Any, caller: str, user: EndUser, request_id: str) -> dict[str, Any]:
        actor = actor_for(caller, user)
        result = deps.executor.execute(
            request, lambda attempt: build_plan(request, deps.datasets, actor, request_id, attempt)
        )
        return result.model_dump()

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/actions/{action_type}:prepare")
    async def prepare(action_type: str, body: dict[str, Any], http: Request) -> dict[str, Any]:
        request = _parse(action_type, body)
        _, user = authorize(http, action_type, request)
        token, expires = deps.tokens.mint(request, user)
        return {
            "status": "awaiting_confirmation",
            "action_type": action_type,
            "action": request.action,
            "target_id": request.target_id,
            "summary": request.payload_dict(),
            "request_hash": request.request_hash(),
            "confirmation_token": token,
            "expires_at_epoch": expires,
        }

    @app.post("/v1/actions/{action_type}:commit")
    async def commit(action_type: str, body: CommitBody, http: Request) -> Any:
        request = _parse(action_type, body.request)
        caller, user = authorize(http, action_type, request)
        deps.tokens.verify(body.confirmation_token, request, user)
        request_id = str(uuid.uuid4())
        if body.mode == "async":
            if deps.enqueuer is None:
                raise HTTPException(501, "Async mode is not configured.")
            task_body = TaskBody(
                action_type=action_type,
                request=body.request,
                confirmation_token=body.confirmation_token,
                user_headers={k: http.headers.get(k, "") for k in USER_HEADERS},
                request_id=request_id,
            ).model_dump()
            task_name = deps.enqueuer.enqueue(task_body, task_id=f"{action_type}-{request.idempotency_key}")
            return JSONResponse(
                {"status": "queued", "task": task_name, "request_id": request_id,
                 "idempotency_key": str(request.idempotency_key)},
                status_code=202,
            )
        return run(request, caller, user, request_id)

    @app.post("/v1/tasks/execute")
    async def execute_task(body: TaskBody, http: Request) -> dict[str, Any]:
        request = _parse(body.action_type, body.request)
        caller, user = authorize(http, body.action_type, request, headers=body.user_headers)
        deps.tokens.verify(body.confirmation_token, request, user)
        return run(request, caller, user, body.request_id)

    return app


def deps_from_env() -> ServiceDeps:
    env = os.environ
    project = env["ACTIONS_PROJECT_ID"]
    datasets = Datasets(
        project=project,
        operations=env.get("ACTIONS_OPERATIONS_DATASET", "hotel_operations"),
        guest_services=env.get("ACTIONS_GUEST_SERVICES_DATASET", "hotel_guest_services"),
    )
    audience = env["ACTIONS_AUDIENCE"]
    allowed = frozenset(a.strip() for a in env["ACTIONS_ALLOWED_CALLERS"].split(",") if a.strip())
    enqueuer = None
    if env.get("ACTIONS_TASKS_QUEUE"):
        enqueuer = CloudTasksEnqueuer(TaskQueueConfig(
            project=project,
            location=env.get("ACTIONS_TASKS_LOCATION", "us-east4"),
            queue=env["ACTIONS_TASKS_QUEUE"],
            target_url=audience.rstrip("/") + "/v1/tasks/execute",
            invoker_service_account=env["ACTIONS_TASKS_INVOKER_SA"],
            audience=audience,
        ))
    return ServiceDeps(
        caller_policy=CallerPolicy(audience=audience, allowed_callers=allowed),
        tokens=ConfirmationTokens(secret=env["ACTIONS_CONFIRMATION_SECRET"].encode()),
        executor=Executor(
            runner=BigQueryRunner(project, env.get("ACTIONS_BQ_LOCATION", "us-east4")),
            datasets=datasets,
        ),
        datasets=datasets,
        expected_tenant=env["ACTIONS_EXPECTED_TENANT_ID"],
        enqueuer=enqueuer,
    )


def app_factory() -> FastAPI:
    return create_app(deps_from_env())
