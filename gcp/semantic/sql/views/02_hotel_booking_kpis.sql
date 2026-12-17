-- Booking family (Fabric table 'Booking Pace Daily'; Databricks hotel_booking_kpis).
-- Grain: property_id x service_date (reservation check-in) x channel.
-- booked_revenue is in each property's own currency: never label it USD.
CREATE OR REPLACE VIEW `{{project}}.{{sem}}.hotel_booking_kpis`
OPTIONS (description = "Daily booking pace by property, check-in service date and channel. Measures: Cancellation Rate, No Show Rate, plus Future Bookings and Booked Revenue (source currencies).")
AS
SELECT
  b.property_id,
  p.name AS property_name,
  p.region,
  b.service_date,
  b.channel,
  b.currency,
  b.total_reservations,
  b.future_bookings,
  b.cancelled_bookings,
  b.no_show_bookings,
  b.booked_revenue
FROM `{{project}}.{{svc}}.agg_booking_pace_daily` AS b
LEFT JOIN `{{project}}.{{ops}}.properties` AS p USING (property_id)
