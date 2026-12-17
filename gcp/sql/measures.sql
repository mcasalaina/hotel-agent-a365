-- Headline measures computed from the aggregates, compared by `validate` with values computed
-- locally from the generated CSVs and with the Fabric/Databricks parity figures recorded in
-- databricks/README.md ("Verified parity"). Monetary sums are raw cross-currency sums, as there.
-- @query measures
SELECT
  (SELECT SUM(completed_stays) FROM `${project}.${gs}.agg_property_kpis_daily`) AS completed_stays,
  (SELECT ROUND(100 * SUM(occupied_rooms) / SUM(sellable_rooms), 4)
     FROM `${project}.${gs}.agg_property_kpis_daily`) AS occupancy_pct,
  (SELECT SUM(room_revenue) FROM `${project}.${gs}.agg_property_kpis_daily`) AS room_revenue,
  (SELECT SUM(total_disputes) FROM `${project}.${gs}.agg_disputes_daily`) AS disputes,
  (SELECT SUM(total_requests) FROM `${project}.${gs}.agg_requests_daily`) AS requests,
  (SELECT SUM(covers) FROM `${project}.${gs}.agg_restaurant_daily`) AS restaurant_covers,
  (SELECT SUM(future_bookings) FROM `${project}.${gs}.agg_booking_pace_daily`) AS future_bookings,
  (SELECT SUM(booked_revenue) FROM `${project}.${gs}.agg_booking_pace_daily`) AS booked_revenue,
  (SELECT SUM(total_requests) FROM `${project}.${gs}.agg_maintenance_response_daily`)
    AS maintenance_requests
