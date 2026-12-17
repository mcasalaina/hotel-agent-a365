"""Runs a TransactionPlan with bounded retries and read-after-write verification."""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from hotel_actions.models import ActionResult
from hotel_actions.sql_builder import IDEMPOTENCY_CONFLICT, Datasets, Param, TransactionPlan, to_bigquery_parameters

RETRYABLE_MARKERS = (
    "could not serialize access",
    "concurrent update",
    "aborted due to concurrent",
    "transaction is aborted",
    "rateLimitExceeded",
    "backendError",
    "internalError",
)


class ActionFailed(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


class QueryRunner(Protocol):
    def run(self, sql: str, params: Sequence[Param]) -> list[dict[str, Any]]: ...


class BigQueryRunner:
    def __init__(self, project: str, location: str, client: Any | None = None) -> None:
        from google.cloud import bigquery

        self._bigquery = bigquery
        self._client = client or bigquery.Client(project=project, location=location)

    def run(self, sql: str, params: Sequence[Param]) -> list[dict[str, Any]]:
        config = self._bigquery.QueryJobConfig(query_parameters=to_bigquery_parameters(list(params)))
        job = self._client.query(sql, job_config=config)
        return [dict(row.items()) for row in job.result()]


def is_retryable(exc: Exception) -> bool:
    text = str(exc)
    if text.startswith("Conflict:") or IDEMPOTENCY_CONFLICT in text:
        return False
    code = getattr(exc, "code", None)
    if isinstance(code, int) and (code >= 500 or code == 429):
        return True
    return any(marker.lower() in text.lower() for marker in RETRYABLE_MARKERS)


def _business_message(exc: Exception) -> str | None:
    text = str(exc)
    for marker in ("Conflict:", "does not exist", "does not belong", "must match"):
        if marker in text:
            start = text.find("Conflict:") if "Conflict:" in text else 0
            return text[start:].split(";")[0].strip()
    return None


@dataclass
class Executor:
    runner: QueryRunner
    datasets: Datasets
    max_attempts: int = 4
    base_delay_seconds: float = 0.5
    sleep: Callable[[float], None] = time.sleep

    def execute(self, request: Any, plan_factory: Callable[[int], TransactionPlan]) -> ActionResult:
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            plan = plan_factory(attempt)
            try:
                rows = self.runner.run(plan.script, plan.params)
            except Exception as exc:
                last_error = exc
                if is_retryable(exc) and attempt < self.max_attempts:
                    delay = self.base_delay_seconds * (2 ** (attempt - 1))
                    self.sleep(delay + random.uniform(0, delay / 2))
                    continue
                self._record_failure(plan, exc)
                business = _business_message(exc)
                if business:
                    raise ActionFailed(business, 409 if business.startswith("Conflict:") else 422) from exc
                raise ActionFailed(f"Action failed after {attempt} attempt(s): {type(exc).__name__}", 503) from exc
            outcome = str((rows[0] if rows else {}).get("outcome") or "")
            return self._verify(request, plan, outcome, attempt)
        raise ActionFailed(f"Action failed: {last_error}", 503)

    def _verify(self, request: Any, plan: TransactionPlan, outcome: str, attempts: int) -> ActionResult:
        params = [plan.param_map()[n] for n in ("target_id", "confirmation_id", "request_id")]
        rows = self.runner.run(plan.verify_sql, params)
        row = rows[0] if rows else {}
        target = row.get("target") or {}
        ledger_ok = row.get("ledger_outcome") == outcome
        if outcome == "idempotent_replay":
            verified = ledger_ok and target.get("record_version") is not None
        else:
            verified = (
                ledger_ok
                and target.get("last_confirmation_id") == str(request.confirmation_id)
                and row.get("confirmation_status") == outcome
            )
        if not verified:
            raise ActionFailed("Read-after-write verification failed; the action needs reconciliation.", 500)
        return ActionResult(
            status=outcome,  # type: ignore[arg-type]
            action_type=plan.action_type,
            action=plan.action,
            target_id=plan.target_id,
            confirmation_id=str(request.confirmation_id),
            idempotency_key=str(request.idempotency_key),
            record_version=target.get("record_version"),
            verified=True,
            attempts=attempts,
            extra=dict(plan.extra),
        )

    def _record_failure(self, plan: TransactionPlan, exc: Exception) -> None:
        names = (
            "request_id", "idempotency_key", "confirmation_id", "action_type", "action", "target_id",
            "request_hash", "caller_principal", "user_upn", "tenant_id", "user_scopes",
            "correlation_id", "attempt", "request_ts", "payload_json",
        )
        pm = plan.param_map()
        params = [pm[n] for n in names] + [Param("error", "STRING", str(exc)[:1024])]
        sql = (
            f"INSERT INTO {self.datasets.gs('action_request_ledger')} (request_id, idempotency_key, "
            "confirmation_id, action_type, action, target_id, request_hash, outcome, caller_principal, "
            "user_upn, tenant_id, user_scopes, correlation_id, attempt, received_at, completed_at, error, "
            "payload_json) VALUES (@request_id, @idempotency_key, @confirmation_id, @action_type, @action, "
            "@target_id, @request_hash, 'failed', @caller_principal, @user_upn, @tenant_id, @user_scopes, "
            "@correlation_id, @attempt, @request_ts, CURRENT_TIMESTAMP(), @error, @payload_json)"
        )
        try:
            self.runner.run(sql, params)
        except Exception:  # the failure ledger is best effort; the original error is what matters
            pass
