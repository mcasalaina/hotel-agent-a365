-- Restaurant family (Fabric table 'Restaurant Daily'; Databricks hotel_restaurant_kpis).
-- Grain: property_id x outlet_id x service_date.
CREATE OR REPLACE VIEW `{{project}}.{{sem}}.hotel_restaurant_kpis`
OPTIONS (description = "Daily dining reservations and covers by property and outlet. Measures: Restaurant Reservations, Restaurant Covers.")
AS
SELECT
  r.property_id,
  p.name AS property_name,
  r.outlet_id,
  o.name AS outlet_name,
  o.outlet_type,
  r.service_date,
  r.total_reservations,
  r.confirmed_reservations,
  r.seated_reservations,
  r.cancelled_reservations,
  r.covers
FROM `{{project}}.{{svc}}.agg_restaurant_daily` AS r
LEFT JOIN `{{project}}.{{ops}}.properties` AS p ON p.property_id = r.property_id
LEFT JOIN `{{project}}.{{ops}}.outlets` AS o ON o.outlet_id = r.outlet_id
