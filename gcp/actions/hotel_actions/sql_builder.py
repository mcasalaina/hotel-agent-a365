"""Builds one parameterized BigQuery multi-statement transaction per write action.

Each script, inside a single `BEGIN TRANSACTION ... COMMIT TRANSACTION` block
(https://docs.cloud.google.com/bigquery/docs/transactions):

1. MERGEs lock/state rows for the target entity and the idempotency key, so concurrent
   requests for the same entity or key conflict and one is aborted (then retried).
2. Re-checks the idempotency record under that lock: same hash -> replay, other hash -> Conflict.
3. Validates references and record_version (IF ... RAISE; any failure rolls everything back).
4. MERGEs the business row(s) and appends action_confirmations, idempotency_records,
   audit_events, the request ledger row, and (service requests) action_sagas rows.

All caller values are query parameters; only validated dataset/table identifiers are
interpolated.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from hotel_actions.models import (
    BillingDisputeRequest,
    MaintenanceRequestPayload,
    ReservationRequest,
    RestaurantRequest,
    ServiceRequestRequest,
    SpecialRequestPayload,
)

SERVICE_NAME = "hotel-actions-service"
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,1023}$")
_PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
CONFLICT_PREFIX = "Conflict:"
IDEMPOTENCY_CONFLICT = "Conflict: idempotency key was already used for a different payload."


@dataclass(frozen=True)
class Datasets:
    project: str
    operations: str
    guest_services: str

    def __post_init__(self) -> None:
        if not _PROJECT.match(self.project):
            raise ValueError(f"invalid project id {self.project!r}")
        for name in (self.operations, self.guest_services):
            if not _IDENTIFIER.match(name):
                raise ValueError(f"invalid dataset name {name!r}")

    def ops(self, table: str) -> str:
        return f"`{self.project}.{self.operations}.{table}`"

    def gs(self, table: str) -> str:
        return f"`{self.project}.{self.guest_services}.{table}`"


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    value: Any


@dataclass(frozen=True)
class Actor:
    """Authenticated caller service identity plus the verified end user it acts for."""

    caller_principal: str
    user_upn: str
    tenant_id: str
    scopes: tuple[str, ...] = ()


@dataclass
class TransactionPlan:
    action_type: str
    action: str
    target_table: str
    key_column: str
    target_id: str
    script: str
    params: list[Param]
    validation_messages: tuple[str, ...]
    verify_sql: str
    committed_status: str
    extra: dict[str, Any] = field(default_factory=dict)

    def param_map(self) -> dict[str, Param]:
        return {p.name: p for p in self.params}


class _Builder:
    def __init__(self) -> None:
        self.params: dict[str, Param] = {}
        self.asserts: list[str] = []
        self.messages: list[str] = []
        self.mutations: list[str] = []

    def p(self, name: str, type_: str, value: Any) -> str:
        if name in self.params and self.params[name].value != value:
            raise ValueError(f"parameter {name} bound twice with different values")
        self.params[name] = Param(name, type_, value)
        return f"@{name}"

    def check(self, condition: str, message: str) -> None:
        if "'" in message:
            raise ValueError("assert messages must not contain quotes")
        self.asserts.append(
            f"IF NOT COALESCE(({condition}), FALSE) THEN RAISE USING MESSAGE = '{message}'; END IF;"
        )
        self.messages.append(message)

    def exists_check(self, table: str, key: str, param: str, should_exist: bool, message: str) -> None:
        clause = f"EXISTS(SELECT 1 FROM {table} WHERE {key} = {param})"
        self.check(clause if should_exist else f"NOT {clause}", message)

    def version_check(self, table: str, key: str, param: str, label: str) -> None:
        self.check(
            "@expected_record_version IS NULL OR NOT EXISTS("
            f"SELECT 1 FROM {table} WHERE {key} = {param}) OR "
            f"(SELECT ANY_VALUE(record_version) FROM {table} WHERE {key} = {param}) "
            "= @expected_record_version",
            f"Conflict: stale {label} record_version.",
        )

    def merge(
        self,
        table: str,
        key: str,
        columns: dict[str, str],
        update_overrides: dict[str, str] | None = None,
        pending: str = "FALSE",
    ) -> None:
        overrides = update_overrides or {}
        select = ", ".join(f"{expr} AS {col}" for col, expr in columns.items())
        updates = [f"{col} = {overrides.get(col, f'S.{col}')}" for col in columns if col != key]
        updates += [
            "record_version = COALESCE(T.record_version, 0) + 1",
            "last_modified_at = @request_ts",
            "last_confirmation_id = @confirmation_id",
            f"pending_reconciliation = {pending}",
        ]
        insert_cols = list(columns) + [
            "record_version", "last_modified_at", "last_confirmation_id",
            "pending_reconciliation", "is_fixture",
        ]
        insert_vals = [f"S.{c}" for c in columns] + [
            "1", "@request_ts", "@confirmation_id", pending, "FALSE",
        ]
        self.mutations.append(
            f"MERGE {table} T USING (SELECT {select}) S ON T.{key} = S.{key}\n"
            f"    WHEN MATCHED THEN UPDATE SET {', '.join(updates)}\n"
            f"    WHEN NOT MATCHED THEN INSERT ({', '.join(insert_cols)}) "
            f"VALUES ({', '.join(insert_vals)});"
        )


def _common_params(b: _Builder, request: Any, actor: Actor, request_id: str, attempt: int) -> None:
    b.p("request_id", "STRING", request_id)
    b.p("idempotency_key", "STRING", str(request.idempotency_key))
    b.p("confirmation_id", "STRING", str(request.confirmation_id))
    b.p("expected_record_version", "INT64", request.expected_record_version)
    b.p("request_ts", "TIMESTAMP", request.request_timestamp_utc)
    b.p("request_hash", "STRING", request.request_hash())
    b.p("action_type", "STRING", request.action_type)
    b.p("action", "STRING", request.action)
    b.p("target_id", "STRING", request.target_id)
    b.p("correlation_id", "STRING", request.correlation_id)
    b.p("caller_principal", "STRING", actor.caller_principal)
    b.p("user_upn", "STRING", actor.user_upn)
    b.p("tenant_id", "STRING", actor.tenant_id)
    b.p("user_scopes", "STRING", " ".join(actor.scopes))
    b.p("attempt", "INT64", attempt)
    b.p("entity_lock_key", "STRING", f"entity:{request.action_type}:{request.target_id}")
    b.p("idempotency_lock_key", "STRING", f"idempotency:{request.idempotency_key}")
    payload_json = json.dumps(request.payload_dict(), sort_keys=True, separators=(",", ":"))
    b.p("payload_json", "STRING", payload_json)
    b.p(
        "audit_payload_json",
        "STRING",
        json.dumps(
            {
                "payload": request.payload_dict(),
                "actor": {
                    "caller_principal": actor.caller_principal,
                    "user_upn": actor.user_upn,
                    "tenant_id": actor.tenant_id,
                },
                "request_id": request_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        ),
    )


def _script(ds: Datasets, b: _Builder, committed_status: str, pending: bool, sagas: list[str]) -> str:
    b.p("committed_status", "STRING", committed_status)
    b.p("pending_flag", "BOOL", pending)
    b.p("notebook_name", "STRING", f"{SERVICE_NAME}/{b.params['action_type'].value}")
    body = "\n    ".join(b.asserts + b.mutations + sagas)
    gs = ds.gs
    return f"""DECLARE existing_hash STRING;
DECLARE outcome STRING DEFAULT 'idempotent_replay';
BEGIN
  BEGIN TRANSACTION;
  MERGE {gs('action_locks')} L
  USING (SELECT lock_key FROM UNNEST([@entity_lock_key, @idempotency_lock_key]) AS lock_key) S
  ON L.lock_key = S.lock_key
  WHEN MATCHED THEN UPDATE SET lock_version = L.lock_version + 1, holder_request_id = @request_id,
    state = 'in_transaction', updated_at = CURRENT_TIMESTAMP()
  WHEN NOT MATCHED THEN INSERT (lock_key, lock_version, holder_request_id, state, updated_at)
    VALUES (S.lock_key, 1, @request_id, 'in_transaction', CURRENT_TIMESTAMP());
  SET existing_hash = (SELECT ANY_VALUE(request_hash) FROM {gs('idempotency_records')}
    WHERE idempotency_key = @idempotency_key);
  IF existing_hash IS NOT NULL AND existing_hash != @request_hash THEN
    RAISE USING MESSAGE = '{IDEMPOTENCY_CONFLICT}';
  END IF;
  IF existing_hash IS NULL THEN
    {body}
    SET outcome = @committed_status;
    INSERT INTO {gs('action_confirmations')} (confirmation_id, action_type, target_id, status,
      confirmed_at, idempotency_key, expected_record_version, correlation_id, notebook_name,
      result_json, pending_reconciliation)
    VALUES (@confirmation_id, @action_type, @target_id, outcome, CURRENT_TIMESTAMP(),
      @idempotency_key, @expected_record_version, @correlation_id, @notebook_name,
      TO_JSON_STRING(STRUCT(outcome AS status, @target_id AS result_id,
        @confirmation_id AS confirmation_id)), @pending_flag);
    INSERT INTO {gs('idempotency_records')} (idempotency_key, action_type, result_id, created_at,
      confirmation_id, request_hash, status, notebook_name)
    VALUES (@idempotency_key, @action_type, @target_id, CURRENT_TIMESTAMP(), @confirmation_id,
      @request_hash, outcome, @notebook_name);
    INSERT INTO {gs('audit_events')} (audit_event_id, entity_type, entity_id, action,
      occurred_at, actor_type, confirmation_id, idempotency_key, payload_json)
    VALUES (CONCAT('AUD-', @confirmation_id), @action_type, @target_id, @action,
      CURRENT_TIMESTAMP(), 'api', @confirmation_id, @idempotency_key, @audit_payload_json);
  END IF;
  INSERT INTO {gs('action_request_ledger')} (request_id, idempotency_key, confirmation_id,
    action_type, action, target_id, request_hash, outcome, caller_principal, user_upn,
    tenant_id, user_scopes, correlation_id, attempt, received_at, completed_at, error,
    payload_json)
  VALUES (@request_id, @idempotency_key, @confirmation_id, @action_type, @action, @target_id,
    @request_hash, outcome, @caller_principal, @user_upn, @tenant_id, @user_scopes,
    @correlation_id, @attempt, @request_ts, CURRENT_TIMESTAMP(), NULL, @payload_json);
  UPDATE {gs('action_locks')} SET state = outcome, updated_at = CURRENT_TIMESTAMP()
    WHERE lock_key IN (@entity_lock_key, @idempotency_lock_key) AND holder_request_id = @request_id;
  COMMIT TRANSACTION;
EXCEPTION WHEN ERROR THEN
  ROLLBACK TRANSACTION;
  RAISE USING MESSAGE = @@error.message;
END;
SELECT outcome AS outcome,
  (SELECT AS STRUCT result_id, confirmation_id, status FROM {gs('idempotency_records')}
    WHERE idempotency_key = @idempotency_key LIMIT 1) AS idempotency;
"""


def _verify_sql(table: str, key: str, ds: Datasets) -> str:
    return (
        "SELECT (SELECT AS STRUCT record_version, last_confirmation_id, status "
        f"FROM {table} WHERE {key} = @target_id LIMIT 1) AS target, "
        f"(SELECT status FROM {ds.gs('action_confirmations')} "
        "WHERE confirmation_id = @confirmation_id LIMIT 1) AS confirmation_status, "
        f"(SELECT outcome FROM {ds.gs('action_request_ledger')} "
        "WHERE request_id = @request_id LIMIT 1) AS ledger_outcome"
    )


def build_plan(request: Any, ds: Datasets, actor: Actor, request_id: str, attempt: int = 1) -> TransactionPlan:
    builders = {
        "reservation": _reservation,
        "restaurant_reservation": _restaurant,
        "billing_dispute": _billing,
        "service_request": _service_request,
    }
    return builders[request.action_type](request, ds, actor, request_id, attempt)


def _plan(request: Any, ds: Datasets, b: _Builder, table: str, key: str, status: str,
          pending: bool = False, sagas: list[str] | None = None, extra: dict[str, Any] | None = None) -> TransactionPlan:
    script = _script(ds, b, status, pending, sagas or [])
    return TransactionPlan(
        action_type=request.action_type,
        action=request.action,
        target_table=table,
        key_column=key,
        target_id=request.target_id,
        script=script,
        params=list(b.params.values()),
        validation_messages=tuple(b.messages),
        verify_sql=_verify_sql(table, key, ds),
        committed_status=status,
        extra=extra or {},
    )


def _reservation(request: ReservationRequest, ds: Datasets, actor: Actor, request_id: str, attempt: int) -> TransactionPlan:
    b = _Builder()
    _common_params(b, request, actor, request_id, attempt)
    p = request.payload
    table = ds.gs("reservations")
    cols = {
        "reservation_id": b.p("target_id", "STRING", p.reservation_id),
        "guest_id": b.p("guest_id", "STRING", p.guest_id),
        "property_id": b.p("property_id", "STRING", p.property_id),
        "room_type_id": b.p("room_type_id", "STRING", p.room_type_id),
        "check_in": b.p("check_in", "DATE", p.check_in),
        "check_out": b.p("check_out", "DATE", p.check_out),
        "status": b.p("status", "STRING", "cancelled" if request.action == "cancel" else p.status),
        "cancellation_policy": b.p("cancellation_policy", "STRING", p.cancellation_policy),
        "room_count": b.p("room_count", "INT64", p.room_count),
        "rate_total": b.p("rate_total", "NUMERIC", Decimal(p.rate_total)),
        "currency": b.p("currency", "STRING", p.currency),
        "channel": b.p("channel", "STRING", p.channel),
    }
    b.exists_check(ds.gs("guests"), "guest_id", "@guest_id", True, "Guest does not exist.")
    b.exists_check(ds.ops("properties"), "property_id", "@property_id", True, "Property does not exist.")
    b.exists_check(ds.ops("room_types"), "room_type_id", "@room_type_id", True, "Room type does not exist.")
    b.check(
        f"EXISTS(SELECT 1 FROM {ds.ops('room_types')} WHERE room_type_id = @room_type_id "
        "AND property_id = @property_id)",
        "Room type does not belong to the requested property.",
    )
    b.check(
        f"(SELECT ANY_VALUE(currency) FROM {ds.ops('properties')} WHERE property_id = @property_id) "
        "= @currency",
        "Reservation currency must match the property currency.",
    )
    create = request.action == "create"
    b.exists_check(table, "reservation_id", "@target_id", not create,
                   "Conflict: reservation already exists." if create else "Conflict: reservation does not exist.")
    b.version_check(table, "reservation_id", "@target_id", "reservation")
    b.merge(table, "reservation_id", cols)
    return _plan(request, ds, b, table, "reservation_id", "committed")


def _restaurant(request: RestaurantRequest, ds: Datasets, actor: Actor, request_id: str, attempt: int) -> TransactionPlan:
    b = _Builder()
    _common_params(b, request, actor, request_id, attempt)
    p = request.payload
    table = ds.gs("restaurant_reservations")
    cols = {
        "restaurant_reservation_id": b.p("target_id", "STRING", p.restaurant_reservation_id),
        "guest_id": b.p("guest_id", "STRING", p.guest_id),
        "property_id": b.p("property_id", "STRING", p.property_id),
        "outlet_id": b.p("outlet_id", "STRING", p.outlet_id),
        "reservation_at": b.p("reservation_at", "TIMESTAMP", p.reservation_at),
        "party_size": b.p("party_size", "INT64", p.party_size),
        "status": b.p("status", "STRING", "cancelled" if request.action == "cancel" else p.status),
    }
    b.exists_check(ds.gs("guests"), "guest_id", "@guest_id", True, "Guest does not exist.")
    b.exists_check(ds.ops("outlets"), "outlet_id", "@outlet_id", True, "Outlet does not exist.")
    b.check(
        f"EXISTS(SELECT 1 FROM {ds.ops('outlets')} WHERE outlet_id = @outlet_id AND property_id = @property_id)",
        "Outlet does not belong to the requested property.",
    )
    create = request.action == "create"
    b.exists_check(
        table, "restaurant_reservation_id", "@target_id", not create,
        "Conflict: restaurant reservation already exists." if create
        else "Conflict: restaurant reservation does not exist.",
    )
    b.version_check(table, "restaurant_reservation_id", "@target_id", "restaurant reservation")
    b.merge(table, "restaurant_reservation_id", cols)
    return _plan(request, ds, b, table, "restaurant_reservation_id", "committed")


def _billing(request: BillingDisputeRequest, ds: Datasets, actor: Actor, request_id: str, attempt: int) -> TransactionPlan:
    b = _Builder()
    _common_params(b, request, actor, request_id, attempt)
    p = request.payload
    table = ds.gs("billing_disputes")
    status = "resolved" if request.action == "resolve" else (p.status or "open")
    cols = {
        "billing_dispute_id": b.p("target_id", "STRING", p.billing_dispute_id),
        "folio_id": b.p("folio_id", "STRING", p.folio_id),
        "dispute_type": b.p("dispute_type", "STRING", p.dispute_type),
        "status": b.p("status", "STRING", status),
        "amount": b.p("amount", "NUMERIC", Decimal(p.amount)),
        "opened_at": f"COALESCE({b.p('opened_at', 'TIMESTAMP', p.opened_at)}, @request_ts)",
    }
    b.exists_check(ds.gs("folios"), "folio_id", "@folio_id", True, "Folio does not exist.")
    opening = request.action == "open"
    b.exists_check(
        table, "billing_dispute_id", "@target_id", not opening,
        "Conflict: billing dispute already exists." if opening else "Conflict: billing dispute does not exist.",
    )
    b.version_check(table, "billing_dispute_id", "@target_id", "billing dispute")
    b.merge(table, "billing_dispute_id", cols, update_overrides={"opened_at": "COALESCE(@opened_at, T.opened_at)"})
    return _plan(request, ds, b, table, "billing_dispute_id", "committed")


def _service_request(request: ServiceRequestRequest, ds: Datasets, actor: Actor, request_id: str, attempt: int) -> TransactionPlan:
    b = _Builder()
    _common_params(b, request, actor, request_id, attempt)
    p = request.payload
    saga_id = f"SAGA-{request.confirmation_id}"
    b.p("saga_id", "STRING", saga_id)
    create = request.action == "create"
    saga_insert = (
        f"INSERT INTO {ds.gs('action_sagas')} (saga_id, action_type, confirmation_id, "
        "guest_services_entity_id, operations_entity_id, state, pending_reconciliation, created_at, "
        "updated_at, details_json) VALUES (@saga_id, {action_type}, @confirmation_id, {gs_entity}, "
        "{ops_entity}, {state}, {pending}, @request_ts, @request_ts, @payload_json);"
    )
    if isinstance(p, SpecialRequestPayload):
        table = ds.gs("special_requests")
        cols = {
            "special_request_id": b.p("target_id", "STRING", p.entity_id),
            "reservation_id": b.p("reservation_id", "STRING", p.reservation_id),
            "guest_id": b.p("guest_id", "STRING", p.guest_id),
            "request_type": b.p("request_type", "STRING", p.request_type),
            "status": b.p("status", "STRING", p.status),
            "requested_at": b.p("requested_at", "TIMESTAMP", p.requested_at),
            "details": b.p("details", "STRING", p.details),
        }
        b.p("property_id", "STRING", p.property_id)
        b.check(
            f"EXISTS(SELECT 1 FROM {ds.gs('reservations')} WHERE reservation_id = @reservation_id "
            "AND guest_id = @guest_id AND property_id = @property_id)",
            "Reservation does not exist.",
        )
        b.exists_check(
            table, "special_request_id", "@target_id", not create,
            "Conflict: special request already exists." if create else "Conflict: special request does not exist.",
        )
        b.version_check(table, "special_request_id", "@target_id", "special request")
        follow_up = p.create_operations_follow_up
        b.merge(table, "special_request_id", cols, pending="TRUE" if follow_up else "FALSE")
        sagas = []
        if follow_up:
            sagas.append(saga_insert.format(
                action_type="'special_request_follow_up'", gs_entity="@target_id", ops_entity="NULL",
                state="'pending_reconciliation'", pending="TRUE"))
        status = "pending_reconciliation" if follow_up else "committed"
        return _plan(request, ds, b, table, "special_request_id", status, pending=follow_up,
                     sagas=sagas, extra={"scope": p.scope, **({"saga_id": saga_id} if follow_up else {})})

    assert isinstance(p, MaintenanceRequestPayload)
    table = ds.ops("maintenance_requests")
    cols = {
        "maintenance_request_id": b.p("target_id", "STRING", p.entity_id),
        "property_id": b.p("property_id", "STRING", p.property_id),
        "stay_id": b.p("stay_id", "STRING", p.stay_id),
        "room_id": b.p("room_id", "STRING", p.room_id),
        "request_type": b.p("request_type", "STRING", p.request_type),
        "status": b.p("status", "STRING", p.status),
        "reported_at": b.p("reported_at", "TIMESTAMP", p.reported_at),
    }
    b.check(
        f"EXISTS(SELECT 1 FROM {ds.gs('stays')} WHERE stay_id = @stay_id AND property_id = @property_id)",
        "Stay does not exist at the requested property.",
    )
    b.exists_check(
        table, "maintenance_request_id", "@target_id", not create,
        "Conflict: maintenance request already exists." if create
        else "Conflict: maintenance request does not exist.",
    )
    b.version_check(table, "maintenance_request_id", "@target_id", "maintenance request")
    b.merge(table, "maintenance_request_id", cols)
    work_order_id = p.work_order_id or f"WO-{p.entity_id}"
    wo_status = "completed" if request.action == "resolve" else (p.work_order_status or "assigned")
    wo_cols = {
        "work_order_id": b.p("work_order_id", "STRING", work_order_id),
        "maintenance_request_id": "@target_id",
        "property_id": "@property_id",
        "status": b.p("work_order_status", "STRING", wo_status),
        "priority": b.p("priority", "STRING", p.priority),
        "opened_at": "@request_ts",
    }
    b.merge(ds.ops("work_orders"), "work_order_id", wo_cols, update_overrides={"opened_at": "T.opened_at"})
    sagas = [saga_insert.format(
        action_type="'maintenance_request'", gs_entity="NULL", ops_entity="@target_id",
        state="'committed'", pending="FALSE")]
    return _plan(request, ds, b, table, "maintenance_request_id", "committed", sagas=sagas,
                 extra={"scope": p.scope, "work_order_id": work_order_id, "saga_id": saga_id})


def to_bigquery_parameters(params: list[Param]) -> list[Any]:
    from google.cloud import bigquery

    return [bigquery.ScalarQueryParameter(p.name, p.type, p.value) for p in params]
