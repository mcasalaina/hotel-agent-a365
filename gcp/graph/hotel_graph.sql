-- BigQuery property graph for the hotel ontology (port of fabric/ontology and
-- databricks/ontology.sql): 10 node tables, 8 edge tables. Labels match the Fabric
-- EntityType and RelationshipType names; properties match the Fabric DataBindings.
-- Rendered by gcp/graph/graph.py from gcp/config.json ({{project}}, {{ops}}, {{svc}}, {{sem}}, {{graph}}).
-- Guest.email is PII and deliberately not exposed (the Fabric Guest entity omits it too).
-- Outlet has no relationship in the source ontology, so it is an isolated node here as well.
CREATE PROPERTY GRAPH `{{project}}.{{sem}}.{{graph}}`
  NODE TABLES (
    `{{project}}.{{ops}}.properties` AS Property
      KEY (property_id)
      LABEL Property PROPERTIES (property_id, name AS property_name, region, city, currency),
    `{{project}}.{{ops}}.rooms` AS Room
      KEY (room_id)
      LABEL Room PROPERTIES (room_id, property_id, room_type_id, room_number, room_status),
    `{{project}}.{{svc}}.guests` AS Guest
      KEY (guest_id)
      LABEL Guest PROPERTIES (guest_id, first_name, last_name, country),
    `{{project}}.{{svc}}.reservations` AS Reservation
      KEY (reservation_id)
      LABEL Reservation PROPERTIES (reservation_id, guest_id, property_id, check_in, status),
    `{{project}}.{{svc}}.stays` AS Stay
      KEY (stay_id)
      LABEL Stay PROPERTIES (stay_id, reservation_id, property_id, room_id, status),
    `{{project}}.{{ops}}.outlets` AS Outlet
      KEY (outlet_id)
      LABEL Outlet PROPERTIES (outlet_id, property_id, name AS outlet_name, outlet_type),
    `{{project}}.{{svc}}.folios` AS Folio
      KEY (folio_id)
      LABEL Folio PROPERTIES (folio_id, stay_id, property_id, currency, balance),
    `{{project}}.{{svc}}.special_requests` AS SpecialRequest
      KEY (special_request_id)
      LABEL SpecialRequest PROPERTIES (special_request_id, reservation_id, request_type, status),
    `{{project}}.{{ops}}.maintenance_requests` AS MaintenanceRequest
      KEY (maintenance_request_id)
      LABEL MaintenanceRequest PROPERTIES (maintenance_request_id, stay_id, room_id, request_type, status),
    `{{project}}.{{ops}}.work_orders` AS WorkOrder
      KEY (work_order_id)
      LABEL WorkOrder PROPERTIES (work_order_id, maintenance_request_id, priority, status)
  )
  EDGE TABLES (
    `{{project}}.{{ops}}.rooms` AS PropertyHasRoom
      KEY (room_id)
      SOURCE KEY (property_id) REFERENCES Property (property_id)
      DESTINATION KEY (room_id) REFERENCES Room (room_id)
      LABEL PropertyHasRoom NO PROPERTIES,
    `{{project}}.{{svc}}.reservations` AS GuestBookedReservation
      KEY (reservation_id)
      SOURCE KEY (guest_id) REFERENCES Guest (guest_id)
      DESTINATION KEY (reservation_id) REFERENCES Reservation (reservation_id)
      LABEL GuestBookedReservation NO PROPERTIES,
    `{{project}}.{{svc}}.stays` AS ReservationResultedInStay
      KEY (stay_id)
      SOURCE KEY (reservation_id) REFERENCES Reservation (reservation_id)
      DESTINATION KEY (stay_id) REFERENCES Stay (stay_id)
      LABEL ReservationResultedInStay NO PROPERTIES,
    `{{project}}.{{svc}}.stays` AS StayAssignedRoom
      KEY (stay_id)
      SOURCE KEY (stay_id) REFERENCES Stay (stay_id)
      DESTINATION KEY (room_id) REFERENCES Room (room_id)
      LABEL StayAssignedRoom NO PROPERTIES,
    `{{project}}.{{svc}}.folios` AS StayHasFolio
      KEY (folio_id)
      SOURCE KEY (stay_id) REFERENCES Stay (stay_id)
      DESTINATION KEY (folio_id) REFERENCES Folio (folio_id)
      LABEL StayHasFolio NO PROPERTIES,
    `{{project}}.{{svc}}.special_requests` AS ReservationHasSpecialRequest
      KEY (special_request_id)
      SOURCE KEY (reservation_id) REFERENCES Reservation (reservation_id)
      DESTINATION KEY (special_request_id) REFERENCES SpecialRequest (special_request_id)
      LABEL ReservationHasSpecialRequest NO PROPERTIES,
    `{{project}}.{{ops}}.maintenance_requests` AS StayTriggeredMaintenanceRequest
      KEY (maintenance_request_id)
      SOURCE KEY (stay_id) REFERENCES Stay (stay_id)
      DESTINATION KEY (maintenance_request_id) REFERENCES MaintenanceRequest (maintenance_request_id)
      LABEL StayTriggeredMaintenanceRequest NO PROPERTIES,
    `{{project}}.{{ops}}.work_orders` AS MaintenanceRequestTracksWorkOrder
      KEY (work_order_id)
      SOURCE KEY (maintenance_request_id) REFERENCES MaintenanceRequest (maintenance_request_id)
      DESTINATION KEY (work_order_id) REFERENCES WorkOrder (work_order_id)
      LABEL MaintenanceRequestTracksWorkOrder NO PROPERTIES
  )
