-- Request family (Fabric table 'Requests Daily'; Databricks hotel_request_kpis).
-- Grain: property_id x service_date (requested) x request_type.
CREATE OR REPLACE VIEW `{{project}}.{{sem}}.hotel_request_kpis`
OPTIONS (description = "Daily guest special requests by property, requested date and request type. Measures: Requests, Open Request Count, Pending Reconciliation Request Count.")
AS
SELECT
  r.property_id,
  p.name AS property_name,
  r.service_date,
  r.request_type,
  r.total_requests,
  r.open_requests,
  r.confirmed_requests,
  r.fulfilled_requests,
  r.pending_reconciliation_requests
FROM `{{project}}.{{svc}}.agg_requests_daily` AS r
LEFT JOIN `{{project}}.{{ops}}.properties` AS p USING (property_id)
