-- Property KPI family (Fabric table 'Property KPI Daily'; Databricks hotel_property_kpis).
-- Grain: property_id x service_date. Disputes are pre-aggregated to the same grain and
-- FULL OUTER joined so chain totals of Disputes / Dispute Rate equal the Fabric model,
-- where Disputes Daily and Property KPI Daily are filtered independently by Property/Date.
-- room_revenue is in each property's own currency (8 currencies): never label it USD.
CREATE OR REPLACE VIEW `{{project}}.{{sem}}.hotel_property_kpis`
OPTIONS (description = "Daily property KPI components (sellable/occupied rooms, room revenue in source currency, completed stays, room nights, disputes). Measures: OCC, ADR, RevPAR, ALOS, Room Revenue, Completed Stay Count, Dispute Rate, Food and Beverage Revenue (undefined), TRevPAR (undefined).")
AS
WITH disputes AS (
  SELECT property_id, service_date, SUM(total_disputes) AS disputes
  FROM `{{project}}.{{svc}}.agg_disputes_daily`
  GROUP BY property_id, service_date
),
kpi AS (
  SELECT
    COALESCE(k.property_id, d.property_id) AS property_id,
    COALESCE(k.service_date, d.service_date) AS service_date,
    k.currency,
    k.sellable_rooms,
    k.occupied_rooms,
    k.room_revenue,
    k.completed_stays,
    k.room_nights,
    k.total_reservations,
    COALESCE(d.disputes, 0) AS disputes
  FROM `{{project}}.{{svc}}.agg_property_kpis_daily` AS k
  FULL OUTER JOIN disputes AS d
    ON d.property_id = k.property_id AND d.service_date = k.service_date
)
SELECT
  kpi.property_id,
  p.name AS property_name,
  p.region,
  p.city,
  p.country,
  kpi.service_date,
  COALESCE(kpi.currency, p.currency) AS currency,
  kpi.sellable_rooms,
  kpi.occupied_rooms,
  kpi.room_revenue,
  kpi.completed_stays,
  kpi.room_nights,
  kpi.total_reservations,
  kpi.disputes
FROM kpi
LEFT JOIN `{{project}}.{{ops}}.properties` AS p USING (property_id)
