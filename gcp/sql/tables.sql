-- Authoritative table bodies, ported from fabric/notebooks/initial_load.ipynb.
-- Each `-- @table <name>` section is one SELECT. The CLI wraps it in
--   CREATE [OR REPLACE] TABLE `${project}.${dataset}.<name>` (<explicit columns>) ... AS <select>
-- and the SELECT column order must match the table spec in gcp/load/bq_specs.py.
-- `${dataset}` is the table's own dataset; `_stg_<source>` tables are the raw CSV loads.
-- `${mutation_columns}` expands to the add_mutation_metadata() defaults:
--   record_version=1, last_modified_at=CURRENT_TIMESTAMP(), last_confirmation_id=NULL,
--   pending_reconciliation=FALSE, is_fixture=TRUE.

-- @table properties
SELECT * FROM `${project}.${dataset}._stg_properties`

-- @table room_types
SELECT * FROM `${project}.${dataset}._stg_room_types`

-- @table rooms
SELECT * FROM `${project}.${dataset}._stg_rooms`

-- @table amenities
SELECT * FROM `${project}.${dataset}._stg_amenities`

-- @table property_amenities
SELECT * FROM `${project}.${dataset}._stg_property_amenities`

-- @table daily_inventory
SELECT * FROM `${project}.${dataset}._stg_daily_inventory`

-- @table daily_rates
SELECT * FROM `${project}.${dataset}._stg_daily_rates`

-- @table property_daily_metrics
SELECT * FROM `${project}.${dataset}._stg_property_daily_metrics`

-- @table outlets
SELECT * FROM `${project}.${dataset}._stg_outlets`

-- @table rate_plans
-- rate_plans_df = daily_rates.select("property_id", "rate_plan", "currency").distinct()
SELECT DISTINCT property_id, rate_plan, currency
FROM `${project}.${dataset}._stg_daily_rates`

-- @table maintenance_requests
SELECT *, ${mutation_columns} FROM `${project}.${dataset}._stg_maintenance_requests`

-- @table work_orders
SELECT *, ${mutation_columns} FROM `${project}.${dataset}._stg_work_orders`

-- @table guests
SELECT * FROM `${project}.${dataset}._stg_guests`

-- @table reservations
SELECT *, ${mutation_columns} FROM `${project}.${dataset}._stg_reservations`

-- @table reservation_guests
SELECT
  CONCAT(reservation_id, '::', guest_id) AS reservation_guest_id,
  reservation_id,
  guest_id,
  'primary' AS relationship_type,
  ${mutation_columns}
FROM `${project}.${dataset}._stg_reservations`

-- @table stays
SELECT *, TRUE AS is_fixture FROM `${project}.${dataset}._stg_stays`

-- @table room_assignments
SELECT
  stay_id AS room_assignment_id,
  stay_id,
  room_id,
  property_id,
  actual_check_in AS assigned_at,
  actual_check_out AS released_at,
  ${mutation_columns}
FROM `${project}.${dataset}._stg_stays`

-- @table restaurant_reservations
SELECT *, ${mutation_columns} FROM `${project}.${dataset}._stg_restaurant_reservations`

-- @table folios
SELECT *, TRUE AS is_fixture FROM `${project}.${dataset}._stg_folios`

-- @table folio_transactions
SELECT *, TRUE AS is_fixture FROM `${project}.${dataset}._stg_folio_transactions`

-- @table payments
SELECT *, TRUE AS is_fixture FROM `${project}.${dataset}._stg_payments`

-- @table adjustments
SELECT
  folio_transaction_id AS adjustment_id,
  folio_id,
  amount,
  currency,
  posted_at AS adjusted_at,
  description AS reason,
  ${mutation_columns}
FROM `${project}.${dataset}._stg_folio_transactions`
WHERE transaction_type = 'adjustment'

-- @table billing_disputes
SELECT *, ${mutation_columns} FROM `${project}.${dataset}._stg_billing_disputes`

-- @table special_requests
SELECT *, ${mutation_columns} FROM `${project}.${dataset}._stg_special_requests`

-- @table action_confirmations
SELECT
  *,
  CAST(NULL AS STRING) AS idempotency_key,
  CAST(NULL AS INT64) AS expected_record_version,
  '${correlation_id}' AS correlation_id,
  'HotelInitialLoad' AS notebook_name,
  '{"seed":true}' AS result_json,
  FALSE AS pending_reconciliation
FROM `${project}.${dataset}._stg_action_confirmations`

-- @table idempotency_records
SELECT
  *,
  CAST(NULL AS STRING) AS confirmation_id,
  CAST(NULL AS STRING) AS request_hash,
  'seeded' AS status,
  'HotelInitialLoad' AS notebook_name
FROM `${project}.${dataset}._stg_idempotency_records`

-- @table audit_events
SELECT
  *,
  CAST(NULL AS STRING) AS confirmation_id,
  CAST(NULL AS STRING) AS idempotency_key,
  '{"seed":true}' AS payload_json
FROM `${project}.${dataset}._stg_audit_events`

-- @table action_sagas
-- Created empty, like the Fabric spark.createDataFrame([], schema).
SELECT
  CAST(NULL AS STRING) AS saga_id,
  CAST(NULL AS STRING) AS action_type,
  CAST(NULL AS STRING) AS confirmation_id,
  CAST(NULL AS STRING) AS guest_services_entity_id,
  CAST(NULL AS STRING) AS operations_entity_id,
  CAST(NULL AS STRING) AS state,
  CAST(NULL AS BOOL) AS pending_reconciliation,
  CAST(NULL AS TIMESTAMP) AS created_at,
  CAST(NULL AS TIMESTAMP) AS updated_at,
  CAST(NULL AS STRING) AS details_json
FROM UNNEST([1])
WHERE FALSE
