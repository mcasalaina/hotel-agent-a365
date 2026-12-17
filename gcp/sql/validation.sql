-- Business and fixture checks, ported from fabric/notebooks/validation.ipynb
-- (lakehouse_tables scope) and the pre-write checks in fabric/notebooks/initial_load.ipynb.
-- Each `-- @check <name>` section returns exactly one row with one INT64 column `failures`;
-- 0 means the check passed. Placeholders are rendered by gcp/load/bq_loader.py:
--   ${boundary} ${date_start} ${date_end}   DATE literals (2026-11-08, 2026-05-08, 2027-06-07)
--   ${maria_email}                          canonical GST-000001 email from guests.csv
--   ${fixture_reservation_ids}              RES-* reservation IDs from business_scenarios.json
--   ${fixture_reservation_count}            number of those IDs

-- @check reservation_on_temporal_boundary
SELECT COUNT(*) AS failures FROM `${project}.${gs}.reservations`
WHERE check_in = ${boundary} OR check_out = ${boundary}

-- @check future_reservation_not_after_boundary
SELECT COUNT(*) AS failures FROM `${project}.${gs}.reservations`
WHERE status IN ('future', 'arriving') AND check_in <= ${boundary}

-- @check past_reservation_not_before_boundary
SELECT COUNT(*) AS failures FROM `${project}.${gs}.reservations`
WHERE status IN ('completed', 'departed', 'no_show') AND check_out >= ${boundary}

-- @check in_house_reservation_not_spanning_boundary
SELECT COUNT(*) AS failures FROM `${project}.${gs}.reservations`
WHERE status = 'in_house' AND NOT (check_in < ${boundary} AND check_out > ${boundary})

-- @check stay_on_temporal_boundary
SELECT COUNT(*) AS failures FROM `${project}.${gs}.stays`
WHERE DATE(actual_check_in) = ${boundary} OR DATE(actual_check_out) = ${boundary}

-- @check future_stay_not_after_boundary
SELECT COUNT(*) AS failures FROM `${project}.${gs}.stays`
WHERE status = 'future' AND DATE(actual_check_in) <= ${boundary}

-- @check completed_stay_not_before_boundary
SELECT COUNT(*) AS failures FROM `${project}.${gs}.stays`
WHERE status = 'completed' AND DATE(actual_check_out) >= ${boundary}

-- @check dining_temporal_boundary_classification
SELECT COUNT(*) AS failures FROM `${project}.${gs}.restaurant_reservations`
WHERE DATE(reservation_at) = ${boundary}
   OR (status = 'confirmed' AND DATE(reservation_at) <= ${boundary})
   OR (status = 'seated' AND DATE(reservation_at) >= ${boundary})

-- @check folio_transaction_temporal_consistency
SELECT COUNT(*) AS failures
FROM `${project}.${gs}.folio_transactions` AS ftx
JOIN `${project}.${gs}.folios` AS folio USING (folio_id)
JOIN `${project}.${gs}.reservations` AS res ON res.reservation_id = folio.reservation_id
WHERE DATE(ftx.posted_at) = ${boundary}
   OR DATE(ftx.posted_at) < res.check_in
   OR DATE(ftx.posted_at) >= res.check_out
   OR (res.status = 'future' AND DATE(ftx.posted_at) <= ${boundary})
   OR (res.status = 'completed' AND DATE(ftx.posted_at) >= ${boundary})

-- @check special_request_temporal_consistency
SELECT COUNT(*) AS failures
FROM `${project}.${gs}.special_requests` AS request
JOIN `${project}.${gs}.reservations` AS res USING (reservation_id)
WHERE DATE(request.requested_at) = ${boundary}
   OR DATE(request.requested_at) >= res.check_out
   OR (res.status = 'future' AND DATE(request.requested_at) <= ${boundary})
   OR (res.status = 'completed' AND DATE(request.requested_at) >= ${boundary})

-- @check maria_garcia_reservation_coherent
SELECT IF(COUNT(*) = 1, 0, 1) AS failures FROM `${project}.${gs}.reservations`
WHERE reservation_id = 'RES-FAMILY-2026' AND guest_id = 'GST-000001' AND property_id = 'HTL-004'
  AND room_type_id = 'HTL-004-RT-03' AND room_count = 2 AND check_in = DATE '2026-11-17'
  AND check_out = DATE '2026-11-19' AND status = 'future'

-- @check maria_garcia_identity_matches_source
SELECT IF(COUNT(*) = 1 AND LOGICAL_AND(guest.email = ${maria_email}), 0, 1) AS failures
FROM `${project}.${gs}.reservations` AS res
JOIN `${project}.${gs}.guests` AS guest USING (guest_id)
WHERE res.reservation_id = 'RES-FAMILY-2026' AND res.guest_id = 'GST-000001'
  AND res.property_id = 'HTL-004' AND res.room_type_id = 'HTL-004-RT-03' AND res.room_count = 2
  AND res.check_in = DATE '2026-11-17' AND res.check_out = DATE '2026-11-19'
  AND res.status = 'future' AND guest.first_name = 'Maria' AND guest.last_name = 'Garcia'

-- @check action_confirmations_null_confirmation_id
SELECT COUNT(*) AS failures FROM `${project}.${gs}.action_confirmations`
WHERE confirmation_id IS NULL

-- @check idempotency_records_null_idempotency_key
SELECT COUNT(*) AS failures FROM `${project}.${gs}.idempotency_records`
WHERE idempotency_key IS NULL

-- @check room_property_consistency
SELECT COUNT(*) AS failures
FROM `${project}.${ops}.rooms` AS room
JOIN `${project}.${ops}.room_types` AS type USING (room_type_id)
WHERE room.property_id != type.property_id

-- @check folio_property_currency_consistency
SELECT COUNT(*) AS failures
FROM `${project}.${gs}.folios` AS folio
JOIN `${project}.${ops}.properties` AS property USING (property_id)
WHERE folio.currency != property.currency

-- @check property_currency_consistency
-- initial_load PROPERTY_CURRENCY_TABLES; payments take property_id from their folio.
SELECT COUNT(*) AS failures FROM (
  SELECT property_id, currency FROM `${project}.${gs}.reservations`
  UNION ALL SELECT property_id, currency FROM `${project}.${gs}.folios`
  UNION ALL SELECT folio.property_id, payment.currency
    FROM `${project}.${gs}.payments` AS payment
    JOIN `${project}.${gs}.folios` AS folio USING (folio_id)
  UNION ALL SELECT property_id, currency FROM `${project}.${ops}.daily_rates`
  UNION ALL SELECT property_id, currency FROM `${project}.${ops}.property_daily_metrics`
) AS fact
JOIN `${project}.${ops}.properties` AS property USING (property_id)
WHERE fact.currency != property.currency

-- @check property_daily_metrics_date_coverage
SELECT IF(MIN(service_date) = ${date_start} AND MAX(service_date) = ${date_end}, 0, 1) AS failures
FROM `${project}.${ops}.property_daily_metrics`

-- @check source_date_window
-- initial_load assert_date_window over every SOURCE_TABLE_SPECS date_columns entry.
SELECT COUNTIF(min_date IS NULL OR max_date IS NULL OR min_date < ${date_start}
               OR max_date > ${date_end}) AS failures
FROM (
  SELECT MIN(service_date) AS min_date, MAX(service_date) AS max_date FROM `${project}.${ops}.daily_inventory`
  UNION ALL SELECT MIN(service_date), MAX(service_date) FROM `${project}.${ops}.daily_rates`
  UNION ALL SELECT MIN(service_date), MAX(service_date) FROM `${project}.${ops}.property_daily_metrics`
  UNION ALL SELECT MIN(check_in), MAX(check_in) FROM `${project}.${gs}.reservations`
  UNION ALL SELECT MIN(check_out), MAX(check_out) FROM `${project}.${gs}.reservations`
)

-- @check folio_reconciliation
SELECT COUNT(*) AS failures
FROM `${project}.${gs}.folios` AS folio
LEFT JOIN (
  SELECT folio_id, SUM(amount) AS transaction_total
  FROM `${project}.${gs}.folio_transactions` GROUP BY folio_id
) AS ftx USING (folio_id)
LEFT JOIN (
  SELECT folio_id, SUM(amount) AS payment_total
  FROM `${project}.${gs}.payments` GROUP BY folio_id
) AS pay USING (folio_id)
WHERE IFNULL(ftx.transaction_total, 0) != folio.total_charges + folio.total_adjustments
   OR IFNULL(pay.payment_total, 0) != folio.total_payments
   OR folio.total_charges + folio.total_adjustments - folio.total_payments - folio.total_refunds
      != folio.balance

-- @check fixture_reservations_present
SELECT ${fixture_reservation_count} - COUNT(DISTINCT reservation_id) AS failures
FROM `${project}.${gs}.reservations`
WHERE reservation_id IN UNNEST(${fixture_reservation_ids})

-- @check fixture_restaurant_reservation_present
SELECT IF(COUNT(*) = 1, 0, 1) AS failures FROM `${project}.${gs}.restaurant_reservations`
WHERE restaurant_reservation_id = 'RR-DINING'

-- @check fixture_prearrival_request_present
SELECT IF(COUNT(*) = 1, 0, 1) AS failures FROM `${project}.${gs}.special_requests`
WHERE special_request_id = 'SR-PREARRIVAL'

-- @check fixture_maintenance_request_present
SELECT IF(COUNT(*) = 1, 0, 1) AS failures FROM `${project}.${ops}.maintenance_requests`
WHERE maintenance_request_id = 'MR-HVAC'

-- @check fixture_in_stay_traversal
-- RES-INSTAY -> GST-000006 -> STY-0000002 -> MR-HVAC -> WO-HVAC (the Genie/Fabric agent check).
SELECT IF(COUNT(*) = 1, 0, 1) AS failures
FROM `${project}.${gs}.reservations` AS res
JOIN `${project}.${gs}.stays` AS stay USING (reservation_id)
JOIN `${project}.${ops}.maintenance_requests` AS mr ON mr.stay_id = stay.stay_id
JOIN `${project}.${ops}.work_orders` AS wo USING (maintenance_request_id)
WHERE res.reservation_id = 'RES-INSTAY' AND res.guest_id = 'GST-000006'
  AND stay.stay_id = 'STY-0000002' AND mr.maintenance_request_id = 'MR-HVAC'
  AND wo.work_order_id = 'WO-HVAC'

-- @check family_reservation_has_no_stay
SELECT COUNT(*) AS failures FROM `${project}.${gs}.stays` WHERE reservation_id = 'RES-FAMILY-2026'
