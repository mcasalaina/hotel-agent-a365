-- Six curated aggregates, ported from fabric/notebooks/aggregate_refresh.ipynb (PySpark) to
-- GoogleSQL. Like Fabric, the aggregates read the operations tables through the ops_* shortcut
-- views in the guest-services dataset and are written to the guest-services dataset.
-- Each `-- @table <name>` section is a SELECT that the CLI wraps in
--   CREATE OR REPLACE TABLE `${project}.${gs}.<name>` CLUSTER BY ... OPTIONS(...) AS <select>
-- Port notes:
--   * F.to_date(timestamp) -> DATE(timestamp) (UTC, matching the Fabric/Databricks session zone).
--   * Spark greatest() ignores NULLs; BigQuery GREATEST() returns NULL, hence IFNULL(..., 1).
--   * F.first("currency") -> ANY_VALUE(currency) (currency is constant per property).
--   * (unix_timestamp(a) - unix_timestamp(b)) / 60.0 -> (UNIX_SECONDS(a) - UNIX_SECONDS(b)) / 60.0.

-- @table agg_property_kpis_daily
WITH completed_stay_daily AS (
  SELECT
    property_id,
    DATE(actual_check_in) AS service_date,
    COUNT(stay_id) AS completed_stays,
    SUM(GREATEST(IFNULL(DATE_DIFF(DATE(actual_check_out), DATE(actual_check_in), DAY), 1), 1))
      AS room_nights
  FROM `${project}.${gs}.stays`
  WHERE status = 'completed'
  GROUP BY property_id, service_date
),
reservation_daily AS (
  SELECT property_id, check_in AS service_date, COUNT(reservation_id) AS total_reservations
  FROM `${project}.${gs}.reservations`
  GROUP BY property_id, service_date
)
SELECT
  ops.property_id,
  ops.service_date,
  ops.currency,
  ops.sellable_rooms,
  ops.occupied_rooms,
  ops.room_revenue,
  IFNULL(stays.completed_stays, 0) AS completed_stays,
  IFNULL(stays.room_nights, 0) AS room_nights,
  IFNULL(res.total_reservations, 0) AS total_reservations
FROM `${project}.${gs}.ops_property_daily_metrics` AS ops
LEFT JOIN completed_stay_daily AS stays USING (property_id, service_date)
LEFT JOIN reservation_daily AS res USING (property_id, service_date)

-- @table agg_booking_pace_daily
SELECT
  property_id,
  check_in AS service_date,
  channel,
  COUNT(reservation_id) AS total_reservations,
  SUM(IF(status = 'future', 1, 0)) AS future_bookings,
  SUM(IF(status = 'cancelled', 1, 0)) AS cancelled_bookings,
  SUM(IF(status = 'no_show', 1, 0)) AS no_show_bookings,
  SUM(rate_total) AS booked_revenue,
  ANY_VALUE(currency) AS currency
FROM `${project}.${gs}.reservations`
GROUP BY property_id, service_date, channel

-- @table agg_restaurant_daily
SELECT
  property_id,
  outlet_id,
  DATE(reservation_at) AS service_date,
  COUNT(restaurant_reservation_id) AS total_reservations,
  SUM(IF(status = 'confirmed', 1, 0)) AS confirmed_reservations,
  SUM(IF(status = 'seated', 1, 0)) AS seated_reservations,
  SUM(IF(status = 'cancelled', 1, 0)) AS cancelled_reservations,
  SUM(party_size) AS covers
FROM `${project}.${gs}.restaurant_reservations`
GROUP BY property_id, outlet_id, service_date

-- @table agg_disputes_daily
SELECT
  folio.property_id,
  DATE(dispute.opened_at) AS service_date,
  dispute.dispute_type,
  COUNT(dispute.billing_dispute_id) AS total_disputes,
  SUM(IF(dispute.status = 'open', 1, 0)) AS open_disputes,
  SUM(IF(dispute.status = 'under_review', 1, 0)) AS under_review_disputes,
  SUM(IF(dispute.status = 'resolved', 1, 0)) AS resolved_disputes,
  SUM(dispute.amount) AS dispute_amount
FROM `${project}.${gs}.billing_disputes` AS dispute
JOIN `${project}.${gs}.folios` AS folio USING (folio_id)
GROUP BY property_id, service_date, dispute_type

-- @table agg_requests_daily
SELECT
  res.property_id,
  DATE(request.requested_at) AS service_date,
  request.request_type,
  COUNT(request.special_request_id) AS total_requests,
  SUM(IF(request.status = 'requested', 1, 0)) AS open_requests,
  SUM(IF(request.status = 'confirmed', 1, 0)) AS confirmed_requests,
  SUM(IF(request.status = 'fulfilled', 1, 0)) AS fulfilled_requests,
  SUM(IF(request.pending_reconciliation, 1, 0)) AS pending_reconciliation_requests
FROM `${project}.${gs}.special_requests` AS request
JOIN (SELECT reservation_id, property_id FROM `${project}.${gs}.reservations`) AS res
  USING (reservation_id)
GROUP BY property_id, service_date, request_type

-- @table agg_maintenance_response_daily
SELECT
  request.property_id,
  DATE(request.reported_at) AS service_date,
  request.request_type,
  COUNT(request.maintenance_request_id) AS total_requests,
  AVG(IF(work.work_opened_at IS NOT NULL,
         (UNIX_SECONDS(work.work_opened_at) - UNIX_SECONDS(request.reported_at)) / 60.0,
         NULL)) AS avg_response_minutes,
  SUM(IF(request.status = 'open', 1, 0)) AS open_requests,
  SUM(IF(request.status = 'in_progress', 1, 0)) AS in_progress_requests,
  SUM(IF(request.status = 'resolved', 1, 0)) AS resolved_requests
FROM `${project}.${gs}.ops_maintenance_requests` AS request
LEFT JOIN (
  SELECT maintenance_request_id, opened_at AS work_opened_at
  FROM `${project}.${gs}.ops_work_orders`
) AS work USING (maintenance_request_id)
GROUP BY property_id, service_date, request_type
