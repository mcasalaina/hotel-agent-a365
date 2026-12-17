-- Maintenance family (Fabric table 'Maintenance Response Daily'; Databricks hotel_maintenance_kpis).
-- Grain: property_id x service_date (reported) x request_type.
-- Maintenance Response Minutes is the unweighted AVG of the daily means, as in Fabric.
CREATE OR REPLACE VIEW `{{project}}.{{sem}}.hotel_maintenance_kpis`
OPTIONS (description = "Daily maintenance request response by property, reported date and request type. Measures: Maintenance Response Minutes, Maintenance Response Hours (unweighted average of daily means).")
AS
SELECT
  m.property_id,
  p.name AS property_name,
  m.service_date,
  m.request_type,
  m.total_requests,
  m.avg_response_minutes,
  m.open_requests,
  m.in_progress_requests,
  m.resolved_requests
FROM `{{project}}.{{svc}}.agg_maintenance_response_daily` AS m
LEFT JOIN `{{project}}.{{ops}}.properties` AS p USING (property_id)
