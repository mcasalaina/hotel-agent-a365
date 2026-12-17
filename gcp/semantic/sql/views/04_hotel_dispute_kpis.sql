-- Dispute family (Fabric table 'Disputes Daily'; Databricks hotel_dispute_kpis).
-- Grain: property_id x service_date (dispute opened) x dispute_type.
CREATE OR REPLACE VIEW `{{project}}.{{sem}}.hotel_dispute_kpis`
OPTIONS (description = "Daily billing disputes by property, opened date and dispute type. Measures: Disputes, Open Dispute Count, Total Dispute Amount (source currencies).")
AS
SELECT
  d.property_id,
  p.name AS property_name,
  d.service_date,
  d.dispute_type,
  d.total_disputes,
  d.open_disputes,
  d.under_review_disputes,
  d.resolved_disputes,
  d.dispute_amount
FROM `{{project}}.{{svc}}.agg_disputes_daily` AS d
LEFT JOIN `{{project}}.{{ops}}.properties` AS p USING (property_id)
