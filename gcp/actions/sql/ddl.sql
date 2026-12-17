-- Write-actions control tables for the hotel actions service.
-- Render with: sed -e "s/PROJECT_ID/<project>/g" -e "s/GUEST_SERVICES_DATASET/<dataset>/g" sql/ddl.sql
-- The business tables, action_confirmations, idempotency_records, audit_events, and
-- action_sagas are created by gcp/load (gcp/load/bq_specs.py).

-- One row per attempted request (committed, idempotent_replay, pending_reconciliation, or failed).
CREATE TABLE IF NOT EXISTS `PROJECT_ID.GUEST_SERVICES_DATASET.action_request_ledger` (
  request_id STRING NOT NULL,
  idempotency_key STRING NOT NULL,
  confirmation_id STRING NOT NULL,
  action_type STRING NOT NULL,
  action STRING NOT NULL,
  target_id STRING,
  request_hash STRING NOT NULL,
  outcome STRING NOT NULL,
  caller_principal STRING NOT NULL,
  user_upn STRING,
  tenant_id STRING,
  user_scopes STRING,
  correlation_id STRING,
  attempt INT64 NOT NULL,
  received_at TIMESTAMP NOT NULL,
  completed_at TIMESTAMP,
  error STRING,
  payload_json STRING
)
PARTITION BY DATE(received_at)
CLUSTER BY action_type, idempotency_key
OPTIONS (description = 'Hotel actions request ledger (append-only).');

-- Lock/state rows. Every action transaction MERGEs the entity and idempotency rows first, so two
-- concurrent transactions touching the same keys conflict and one is aborted and retried.
CREATE TABLE IF NOT EXISTS `PROJECT_ID.GUEST_SERVICES_DATASET.action_locks` (
  lock_key STRING NOT NULL,
  lock_version INT64 NOT NULL,
  holder_request_id STRING NOT NULL,
  state STRING NOT NULL,
  updated_at TIMESTAMP NOT NULL
)
CLUSTER BY lock_key
OPTIONS (description = 'Hotel actions entity and idempotency lock/state rows.');
