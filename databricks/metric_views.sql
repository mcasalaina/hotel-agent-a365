-- Run against the same catalog as the initial load and aggregate refresh.
USE CATALOG hotel;

CREATE OR REPLACE VIEW hotel_guest_services.hotel_property_kpis
WITH METRICS LANGUAGE YAML AS $$
version: 1.1
source: |
  SELECT k.*, p.name AS property_name, p.region, COALESCE(d.disputes, 0) AS disputes
  FROM hotel_guest_services.agg_property_kpis_daily k
  LEFT JOIN hotel_operations.properties p USING (property_id)
  LEFT JOIN (
    SELECT property_id, service_date, SUM(total_disputes) AS disputes
    FROM hotel_guest_services.agg_disputes_daily
    GROUP BY property_id, service_date
  ) d USING (property_id, service_date)
dimensions:
  - name: property_id
    expr: property_id
  - name: property_name
    expr: property_name
  - name: region
    expr: region
  - name: service_date
    expr: service_date
  - name: currency
    expr: currency
measures:
  - name: OCC
    expr: TRY_DIVIDE(SUM(occupied_rooms), SUM(sellable_rooms))
    comment: Occupancy Rate
  - name: ADR
    expr: TRY_DIVIDE(SUM(room_revenue), SUM(occupied_rooms))
    comment: Average Daily Rate
  - name: RevPAR
    expr: TRY_DIVIDE(SUM(room_revenue), SUM(sellable_rooms))
    comment: Revenue Per Available Room
  - name: ALOS
    expr: TRY_DIVIDE(SUM(room_nights), SUM(completed_stays))
    comment: Average Length of Stay
  - name: Room Revenue
    expr: SUM(room_revenue)
    comment: Matches the Fabric measure. Use the currency dimension for single-currency results.
  - name: Completed Stay Count
    expr: SUM(completed_stays)
  - name: Dispute Rate
    expr: TRY_DIVIDE(SUM(disputes), SUM(completed_stays))
    comment: Disputes per completed stay, as in the Fabric model.
  - name: Food and Beverage Revenue
    expr: MAX(CAST(NULL AS DECIMAL(20, 2)))
    comment: Intentionally undefined in the source model, not zero.
  - name: TRevPAR
    expr: MAX(CAST(NULL AS DECIMAL(20, 2)))
    comment: Intentionally undefined in the source model, not zero.
$$;

CREATE OR REPLACE VIEW hotel_guest_services.hotel_booking_kpis
WITH METRICS LANGUAGE YAML AS $$
version: 1.1
source: |
  SELECT b.*, p.name AS property_name, p.region
  FROM hotel_guest_services.agg_booking_pace_daily b
  LEFT JOIN hotel_operations.properties p USING (property_id)
dimensions:
  - name: property_id
    expr: property_id
  - name: property_name
    expr: property_name
  - name: region
    expr: region
  - name: service_date
    expr: service_date
  - name: channel
    expr: channel
  - name: currency
    expr: currency
measures:
  - name: Future Bookings
    expr: SUM(future_bookings)
  - name: Booked Revenue
    expr: SUM(booked_revenue)
  - name: Cancellation Rate
    expr: TRY_DIVIDE(SUM(cancelled_bookings), SUM(total_reservations))
  - name: No Show Rate
    expr: TRY_DIVIDE(SUM(no_show_bookings), SUM(total_reservations))
$$;

CREATE OR REPLACE VIEW hotel_guest_services.hotel_restaurant_kpis
WITH METRICS LANGUAGE YAML AS $$
version: 1.1
source: |
  SELECT r.*, p.name AS property_name, o.name AS outlet_name
  FROM hotel_guest_services.agg_restaurant_daily r
  LEFT JOIN hotel_operations.properties p ON p.property_id = r.property_id
  LEFT JOIN hotel_operations.outlets o ON o.outlet_id = r.outlet_id
dimensions:
  - name: property_id
    expr: property_id
  - name: property_name
    expr: property_name
  - name: outlet_id
    expr: outlet_id
  - name: outlet_name
    expr: outlet_name
  - name: service_date
    expr: service_date
measures:
  - name: Restaurant Reservations
    expr: SUM(total_reservations)
  - name: Restaurant Covers
    expr: SUM(covers)
$$;

CREATE OR REPLACE VIEW hotel_guest_services.hotel_dispute_kpis
WITH METRICS LANGUAGE YAML AS $$
version: 1.1
source: |
  SELECT d.*, p.name AS property_name
  FROM hotel_guest_services.agg_disputes_daily d
  LEFT JOIN hotel_operations.properties p USING (property_id)
dimensions:
  - name: property_id
    expr: property_id
  - name: property_name
    expr: property_name
  - name: service_date
    expr: service_date
  - name: dispute_type
    expr: dispute_type
measures:
  - name: Disputes
    expr: SUM(total_disputes)
  - name: Open Dispute Count
    expr: SUM(open_disputes)
  - name: Total Dispute Amount
    expr: SUM(dispute_amount)
$$;

CREATE OR REPLACE VIEW hotel_guest_services.hotel_request_kpis
WITH METRICS LANGUAGE YAML AS $$
version: 1.1
source: |
  SELECT r.*, p.name AS property_name
  FROM hotel_guest_services.agg_requests_daily r
  LEFT JOIN hotel_operations.properties p USING (property_id)
dimensions:
  - name: property_id
    expr: property_id
  - name: property_name
    expr: property_name
  - name: service_date
    expr: service_date
  - name: request_type
    expr: request_type
measures:
  - name: Requests
    expr: SUM(total_requests)
  - name: Open Request Count
    expr: SUM(open_requests)
  - name: Pending Reconciliation Request Count
    expr: SUM(pending_reconciliation_requests)
$$;

CREATE OR REPLACE VIEW hotel_guest_services.hotel_maintenance_kpis
WITH METRICS LANGUAGE YAML AS $$
version: 1.1
source: |
  SELECT m.*, p.name AS property_name
  FROM hotel_guest_services.agg_maintenance_response_daily m
  LEFT JOIN hotel_operations.properties p USING (property_id)
dimensions:
  - name: property_id
    expr: property_id
  - name: property_name
    expr: property_name
  - name: service_date
    expr: service_date
  - name: request_type
    expr: request_type
measures:
  - name: Maintenance Response Minutes
    expr: AVG(avg_response_minutes)
    comment: Unweighted average of source daily request-type means, as in Fabric.
  - name: Maintenance Response Hours
    expr: AVG(avg_response_minutes) / 60
$$;
