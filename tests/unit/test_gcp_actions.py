"""Offline tests for the GCP hotel actions service: contracts, authorization, SQL, executor, API."""

from __future__ import annotations

import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gcp" / "actions"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from hotel_actions import executor as executor_module  # noqa: E402
from hotel_actions.authz import (  # noqa: E402
    AuthenticationError,
    AuthorizationError,
    CallerPolicy,
    ConfirmationTokens,
    EndUser,
    authorize_end_user,
)
from hotel_actions.executor import ActionFailed, Executor, is_retryable  # noqa: E402
from hotel_actions.main import ServiceDeps, create_app  # noqa: E402
from hotel_actions.models import REQUEST_MODELS  # noqa: E402
from hotel_actions.sql_builder import Actor, Datasets, build_plan  # noqa: E402
from hotel_actions.tasks import TaskQueueConfig, build_task  # noqa: E402

TENANT = "11111111-1111-1111-1111-111111111111"
AUDIENCE = "https://hotel-actions-123.us-east4.run.app"
AGENT_SA = "hotel-agent@test-project.iam.gserviceaccount.com"
SECRET = b"x" * 32
DATASETS = Datasets(project="test-project", operations="hotel_test_operations", guest_services="hotel_test_guest_services")
ACTOR = Actor(caller_principal=AGENT_SA, user_upn="agent@contoso.com", tenant_id=TENANT, scopes=("hotel.staff",))


def reservation(**overrides: Any) -> dict[str, Any]:
    payload = {
        "reservation_id": "RSV-T-0001",
        "guest_id": "GST-00001",
        "property_id": "HTL-001",
        "room_type_id": "RT-HTL-001-KING",
        "check_in": "2026-11-20",
        "check_out": "2026-11-23",
        "room_count": 1,
        "rate_total": "612.00",
        "currency": "USD",
        "channel": "direct",
        "cancellation_policy": "flexible",
    }
    payload.update(overrides.pop("payload", {}))
    body = {
        "action": "create",
        "idempotency_key": "6f1d1a7e-8c1a-4b55-9c9e-3f1b2a0c0001",
        "confirmation_id": "6f1d1a7e-8c1a-4b55-9c9e-3f1b2a0c0002",
        "request_timestamp_utc": "2026-11-08T12:00:00Z",
        "correlation_id": "ref-1",
        "payload": payload,
    }
    body.update(overrides)
    return body


def parse(body: dict[str, Any], action_type: str = "reservation") -> Any:
    return REQUEST_MODELS[action_type].model_validate(body)


def user(scopes: str = "hotel.reservation.write", guests: str = "", tenant: str = TENANT) -> EndUser:
    return EndUser.from_headers({
        "x-hotel-user-upn": "Guest@Contoso.com",
        "x-hotel-tenant-id": tenant,
        "x-hotel-user-scopes": scopes,
        "x-hotel-authorized-guest-ids": guests,
    })


# ---- schema validation ----------------------------------------------------------------------

@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b["payload"].update(unexpected="x"),
        lambda b: b.update(extra_field=1),
        lambda b: b["payload"].update(check_out="2026-11-19"),
        lambda b: b["payload"].update(check_in="2028-01-01", check_out="2028-01-03"),
        lambda b: b["payload"].update(channel="phone"),
        lambda b: b["payload"].update(property_id="HTL-021"),
        lambda b: b["payload"].update(reservation_id="RSV'; DROP TABLE x;--"),
        lambda b: b.update(request_timestamp_utc="2026-11-08T12:00:00"),
        lambda b: b.update(idempotency_key="not-a-uuid"),
        lambda b: b.update(action="delete"),
    ],
)
def test_reservation_schema_rejects_invalid_requests(mutate: Any) -> None:
    body = reservation()
    mutate(body)
    with pytest.raises(ValidationError):
        parse(body)


def test_billing_dispute_requires_record_version_and_service_request_discriminates_scope() -> None:
    dispute = {
        "action": "open",
        "idempotency_key": str(uuid.uuid4()),
        "confirmation_id": str(uuid.uuid4()),
        "request_timestamp_utc": "2026-11-08T12:00:00+00:00",
        "payload": {"billing_dispute_id": "BD-1", "folio_id": "FOL-1", "dispute_type": "minibar", "amount": "12.50"},
    }
    with pytest.raises(ValidationError):
        parse(dispute, "billing_dispute")
    assert parse({**dispute, "expected_record_version": 0}, "billing_dispute").guest_id is None
    service = {
        "action": "create",
        "idempotency_key": str(uuid.uuid4()),
        "confirmation_id": str(uuid.uuid4()),
        "request_timestamp_utc": "2026-11-08T12:00:00Z",
        "payload": {"scope": "maintenance_request", "entity_id": "MR-1", "property_id": "HTL-002", "status": "open",
                    "stay_id": "STY-1", "room_id": "RM-1", "request_type": "hvac",
                    "reported_at": "2026-11-08T11:00:00Z", "priority": "high"},
    }
    assert type(parse(service, "service_request").payload).__name__ == "MaintenanceRequestPayload"
    service["payload"]["details"] = "special-only field"
    with pytest.raises(ValidationError):
        parse(service, "service_request")


def test_request_hash_ignores_timestamps_but_tracks_payload() -> None:
    base = parse(reservation())
    later = parse(reservation(request_timestamp_utc="2026-11-08T13:00:00Z", correlation_id="other"))
    changed = parse(reservation(payload={"room_count": 2}))
    assert base.request_hash() == later.request_hash()
    assert base.request_hash() != changed.request_hash()


# ---- authorization --------------------------------------------------------------------------

def test_confirmation_token_binds_request_user_and_expiry() -> None:
    now = [1_000_000.0]
    tokens = ConfirmationTokens(SECRET, ttl_seconds=60, clock=lambda: now[0])
    request, owner = parse(reservation()), user()
    token, _ = tokens.mint(request, owner)
    tokens.verify(token, request, owner)
    with pytest.raises(AuthorizationError):
        tokens.verify(token, parse(reservation(payload={"room_count": 2})), owner)
    with pytest.raises(AuthorizationError):
        tokens.verify(token, request, EndUser("eve@contoso.com", TENANT, owner.scopes, frozenset()))
    body, sig = token.split(".")
    with pytest.raises(AuthorizationError):
        tokens.verify(f"{body}x.{sig}", request, owner)
    with pytest.raises(AuthorizationError):
        tokens.verify(None, request, owner)
    now[0] += 61
    with pytest.raises(AuthorizationError, match="expired"):
        tokens.verify(token, request, owner)
    with pytest.raises(ValueError):
        ConfirmationTokens(b"short")


def test_caller_policy_checks_audience_and_allowlist() -> None:
    def verifier(token: str, audience: str) -> dict[str, Any]:
        if token == "bad":
            raise ValueError("bad signature")
        email, aud = token.split("|")
        return {"aud": aud, "email": email, "email_verified": True}

    policy = CallerPolicy(AUDIENCE, frozenset({AGENT_SA}), verifier)
    assert policy.authenticate(f"Bearer {AGENT_SA}|{AUDIENCE}") == AGENT_SA
    with pytest.raises(AuthenticationError):
        policy.authenticate(None)
    with pytest.raises(AuthenticationError):
        policy.authenticate("Bearer bad")
    with pytest.raises(AuthenticationError):
        policy.authenticate(f"Bearer {AGENT_SA}|https://other.run.app")
    with pytest.raises(AuthorizationError) as excinfo:
        policy.authenticate(f"Bearer intruder@x.iam.gserviceaccount.com|{AUDIENCE}")
    assert not isinstance(excinfo.value, AuthenticationError)


def test_end_user_authorization_rules() -> None:
    authorize_end_user(user(guests="GST-00001"), "reservation", "GST-00001", TENANT)
    authorize_end_user(user("hotel.reservation.write hotel.staff"), "reservation", "GST-99999", TENANT)
    with pytest.raises(AuthorizationError, match="guest record"):
        authorize_end_user(user(guests="GST-00002"), "reservation", "GST-00001", TENANT)
    with pytest.raises(AuthorizationError, match="lacks scope"):
        authorize_end_user(user("hotel.restaurant_reservation.write hotel.staff"), "reservation", "GST-00001", TENANT)
    with pytest.raises(AuthorizationError, match="tenant"):
        authorize_end_user(user(tenant="22222222-2222-2222-2222-222222222222", guests="GST-00001"),
                           "reservation", "GST-00001", TENANT)
    with pytest.raises(AuthorizationError, match="guest record"):
        authorize_end_user(user("hotel.billing_dispute.write"), "billing_dispute", None, TENANT)
    with pytest.raises(AuthenticationError):
        EndUser.from_headers({"x-hotel-user-upn": "no-at-sign", "x-hotel-tenant-id": TENANT})


# ---- SQL ------------------------------------------------------------------------------------

def test_plan_is_one_parameterized_transaction_without_interpolated_values() -> None:
    request = parse(reservation(payload={"reservation_id": "RSV-UNIQUE-777", "guest_id": "GST-UNIQUE-888"}))
    plan = build_plan(request, DATASETS, ACTOR, "req-1")
    script = plan.script
    assert script.count("BEGIN TRANSACTION;") == 1 and "COMMIT TRANSACTION;" in script
    assert "ROLLBACK TRANSACTION;" in script
    for table in ("action_locks", "idempotency_records", "action_confirmations", "audit_events",
                  "action_request_ledger", "reservations"):
        assert f"`test-project.hotel_test_guest_services.{table}`" in script
    assert script.index("action_locks") < script.index("idempotency_records")
    for value in ("RSV-UNIQUE-777", "GST-UNIQUE-888", AGENT_SA, "agent@contoso.com", "612"):
        assert value not in script
    params = plan.param_map()
    assert params["target_id"].value == "RSV-UNIQUE-777"
    assert params["idempotency_lock_key"].value == f"idempotency:{request.idempotency_key}"
    assert params["user_upn"].value == "agent@contoso.com"
    assert "Conflict: stale reservation record_version." in plan.validation_messages


def test_maintenance_plan_writes_work_order_and_saga() -> None:
    request = parse({
        "action": "create",
        "idempotency_key": str(uuid.uuid4()),
        "confirmation_id": str(uuid.uuid4()),
        "request_timestamp_utc": "2026-11-08T12:00:00Z",
        "payload": {"scope": "maintenance_request", "entity_id": "MR-1", "property_id": "HTL-002", "status": "open",
                    "stay_id": "STY-1", "room_id": "RM-1", "request_type": "hvac",
                    "reported_at": "2026-11-08T11:00:00Z", "priority": "high"},
    }, "service_request")
    plan = build_plan(request, DATASETS, ACTOR, "req-1")
    assert "`test-project.hotel_test_operations.work_orders`" in plan.script
    assert "action_sagas" in plan.script
    assert plan.extra["work_order_id"] == "WO-MR-1"


def test_datasets_reject_injection() -> None:
    with pytest.raises(ValueError):
        Datasets(project="test-project", operations="ops`; DROP", guest_services="gs")


# ---- executor -------------------------------------------------------------------------------

class FakeRunner:
    def __init__(self, script_results: list[Any], verify_row: dict[str, Any] | None = None) -> None:
        self.script_results = list(script_results)
        self.verify_row = verify_row
        self.calls: list[str] = []

    def run(self, sql: str, params: Any) -> list[dict[str, Any]]:
        self.calls.append(sql)
        if "BEGIN TRANSACTION" in sql:
            result = self.script_results.pop(0)
            if isinstance(result, Exception):
                raise result
            return [{"outcome": result}]
        if sql.startswith("INSERT INTO"):
            return []
        return [self.verify_row or {}]


def verified_row(request: Any, outcome: str = "committed") -> dict[str, Any]:
    return {"target": {"record_version": 1, "last_confirmation_id": str(request.confirmation_id)},
            "confirmation_status": outcome, "ledger_outcome": outcome}


def run_executor(runner: FakeRunner, request: Any) -> tuple[Any, list[float]]:
    sleeps: list[float] = []
    executor = Executor(runner, DATASETS, max_attempts=3, base_delay_seconds=0.01, sleep=sleeps.append)
    result = executor.execute(request, lambda attempt: build_plan(request, DATASETS, ACTOR, "req-1", attempt))
    return result, sleeps


def test_executor_retries_concurrent_update_then_verifies() -> None:
    request = parse(reservation())
    runner = FakeRunner([RuntimeError("Transaction is aborted due to concurrent update"), "committed"],
                        verified_row(request))
    result, sleeps = run_executor(runner, request)
    assert result.status == "committed" and result.verified and result.attempts == 2
    assert len(sleeps) == 1


def test_executor_maps_conflicts_and_does_not_retry_them() -> None:
    request = parse(reservation())
    runner = FakeRunner([RuntimeError("Conflict: idempotency key was already used for a different payload.")])
    with pytest.raises(ActionFailed) as excinfo:
        run_executor(runner, request)
    assert excinfo.value.status_code == 409
    assert sum("BEGIN TRANSACTION" in c for c in runner.calls) == 1
    assert any("'failed'" in c for c in runner.calls)


def test_executor_gives_up_after_bounded_retries() -> None:
    request = parse(reservation())
    runner = FakeRunner([RuntimeError("backendError")] * 3)
    with pytest.raises(ActionFailed) as excinfo:
        run_executor(runner, request)
    assert excinfo.value.status_code == 503
    assert sum("BEGIN TRANSACTION" in c for c in runner.calls) == 3


def test_executor_fails_when_read_after_write_does_not_match() -> None:
    request = parse(reservation())
    runner = FakeRunner(["committed"], {**verified_row(request), "confirmation_status": None})
    with pytest.raises(ActionFailed) as excinfo:
        run_executor(runner, request)
    assert excinfo.value.status_code == 500


def test_idempotent_replay_is_verified() -> None:
    request = parse(reservation())
    runner = FakeRunner(["idempotent_replay"], verified_row(request, "idempotent_replay"))
    result, _ = run_executor(runner, request)
    assert result.status == "idempotent_replay"


def test_retry_classification() -> None:
    assert is_retryable(RuntimeError("Could not serialize access to table due to concurrent update"))
    assert not is_retryable(RuntimeError("Conflict: stale reservation record_version."))
    assert not is_retryable(RuntimeError("Guest does not exist."))
    assert executor_module.RETRYABLE_MARKERS


# ---- Cloud Tasks ----------------------------------------------------------------------------

def test_cloud_task_carries_oidc_token_and_dedup_name() -> None:
    pytest.importorskip("google.cloud.tasks_v2")
    config = TaskQueueConfig("test-project", "us-east4", "hotel-actions", f"{AUDIENCE}/v1/tasks/execute",
                             "hotel-actions-tasks@test-project.iam.gserviceaccount.com", AUDIENCE)
    task = build_task(config, {"a": 1}, "reservation-key")
    assert task["name"] == "projects/test-project/locations/us-east4/queues/hotel-actions/tasks/reservation-key"
    assert task["http_request"]["oidc_token"] == {
        "service_account_email": "hotel-actions-tasks@test-project.iam.gserviceaccount.com", "audience": AUDIENCE,
    }


# ---- HTTP API -------------------------------------------------------------------------------

class FakeEnqueuer:
    def __init__(self) -> None:
        self.tasks: list[tuple[dict[str, Any], str]] = []

    def enqueue(self, body: dict[str, Any], task_id: str) -> str:
        self.tasks.append((body, task_id))
        return f"queues/q/tasks/{task_id}"


@pytest.fixture
def api() -> tuple[TestClient, FakeRunner, FakeEnqueuer]:
    def verifier(token: str, audience: str) -> dict[str, Any]:
        if token != "good":
            raise ValueError("bad")
        return {"aud": audience, "email": AGENT_SA, "email_verified": True}

    request = parse(reservation())
    runner = FakeRunner(["committed"], verified_row(request))
    enqueuer = FakeEnqueuer()
    deps = ServiceDeps(
        caller_policy=CallerPolicy(AUDIENCE, frozenset({AGENT_SA}), verifier),
        tokens=ConfirmationTokens(SECRET),
        executor=Executor(runner, DATASETS, sleep=lambda _: None),
        datasets=DATASETS,
        expected_tenant=TENANT,
        enqueuer=enqueuer,  # type: ignore[arg-type]
    )
    return TestClient(create_app(deps)), runner, enqueuer


HEADERS = {
    "Authorization": "Bearer good",
    "X-Hotel-User-Upn": "guest@contoso.com",
    "X-Hotel-Tenant-Id": TENANT,
    "X-Hotel-User-Scopes": "hotel.reservation.write",
    "X-Hotel-Authorized-Guest-Ids": "GST-00001",
}


def test_api_prepare_then_commit_sync(api: Any) -> None:
    client, runner, _ = api
    prepared = client.post("/v1/actions/reservation:prepare", json=reservation(), headers=HEADERS)
    assert prepared.status_code == 200, prepared.text
    assert runner.calls == []
    token = prepared.json()["confirmation_token"]
    committed = client.post("/v1/actions/reservation:commit",
                            json={"request": reservation(), "confirmation_token": token}, headers=HEADERS)
    assert committed.status_code == 200, committed.text
    assert committed.json()["verified"] is True


def test_api_commit_async_enqueues_task(api: Any) -> None:
    client, runner, enqueuer = api
    token = client.post("/v1/actions/reservation:prepare", json=reservation(), headers=HEADERS).json()["confirmation_token"]
    response = client.post("/v1/actions/reservation:commit",
                           json={"request": reservation(), "confirmation_token": token, "mode": "async"}, headers=HEADERS)
    assert response.status_code == 202
    body, task_id = enqueuer.tasks[0]
    assert task_id == "reservation-6f1d1a7e-8c1a-4b55-9c9e-3f1b2a0c0001"
    assert body["user_headers"]["x-hotel-user-upn"] == "guest@contoso.com"
    assert runner.calls == []
    executed = client.post("/v1/tasks/execute", json=body, headers={"Authorization": "Bearer good"})
    assert executed.status_code == 200, executed.text


def test_api_rejects_bad_caller_user_token_and_schema(api: Any) -> None:
    client, runner, _ = api
    assert client.post("/v1/actions/reservation:prepare", json=reservation(),
                       headers={**HEADERS, "Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/v1/actions/reservation:prepare", json=reservation(),
                       headers={**HEADERS, "X-Hotel-Authorized-Guest-Ids": "GST-2"}).status_code == 403
    assert client.post("/v1/actions/reservation:prepare", json=reservation(payload={"room_count": 0}),
                       headers=HEADERS).status_code == 422
    assert client.post("/v1/actions/unknown:prepare", json={}, headers=HEADERS).status_code == 404
    token = client.post("/v1/actions/reservation:prepare", json=reservation(), headers=HEADERS).json()["confirmation_token"]
    tampered = reservation(payload={"room_count": 3})
    assert client.post("/v1/actions/reservation:commit", json={"request": tampered, "confirmation_token": token},
                       headers=HEADERS).status_code == 403
    assert client.post("/v1/actions/reservation:commit",
                       json={"request": reservation(), "confirmation_token": "forged.token-value"},
                       headers=HEADERS).status_code == 403
    assert runner.calls == []
    assert client.get("/healthz").json() == {"status": "ok"}


def test_timestamps_are_normalized_to_utc() -> None:
    request = parse(reservation(request_timestamp_utc="2026-11-08T07:00:00-05:00"))
    assert request.request_timestamp_utc == datetime(2026, 11, 8, 12, tzinfo=UTC)
