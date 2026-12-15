-- Apply once after loading and checking the managed Delta tables.
-- Unity Catalog primary and foreign keys are informational, not enforcement.
USE CATALOG hotel;

ALTER TABLE hotel_operations.properties ALTER COLUMN property_id SET NOT NULL;
ALTER TABLE hotel_operations.rooms ALTER COLUMN room_id SET NOT NULL;
ALTER TABLE hotel_guest_services.guests ALTER COLUMN guest_id SET NOT NULL;
ALTER TABLE hotel_guest_services.reservations ALTER COLUMN reservation_id SET NOT NULL;
ALTER TABLE hotel_guest_services.stays ALTER COLUMN stay_id SET NOT NULL;
ALTER TABLE hotel_operations.outlets ALTER COLUMN outlet_id SET NOT NULL;
ALTER TABLE hotel_guest_services.folios ALTER COLUMN folio_id SET NOT NULL;
ALTER TABLE hotel_guest_services.special_requests ALTER COLUMN special_request_id SET NOT NULL;
ALTER TABLE hotel_operations.maintenance_requests ALTER COLUMN maintenance_request_id SET NOT NULL;
ALTER TABLE hotel_operations.work_orders ALTER COLUMN work_order_id SET NOT NULL;

ALTER TABLE hotel_operations.properties ADD CONSTRAINT property_pk PRIMARY KEY (property_id);
ALTER TABLE hotel_operations.rooms ADD CONSTRAINT room_pk PRIMARY KEY (room_id);
ALTER TABLE hotel_guest_services.guests ADD CONSTRAINT guest_pk PRIMARY KEY (guest_id);
ALTER TABLE hotel_guest_services.reservations ADD CONSTRAINT reservation_pk PRIMARY KEY (reservation_id);
ALTER TABLE hotel_guest_services.stays ADD CONSTRAINT stay_pk PRIMARY KEY (stay_id);
ALTER TABLE hotel_operations.outlets ADD CONSTRAINT outlet_pk PRIMARY KEY (outlet_id);
ALTER TABLE hotel_guest_services.folios ADD CONSTRAINT folio_pk PRIMARY KEY (folio_id);
ALTER TABLE hotel_guest_services.special_requests ADD CONSTRAINT special_request_pk PRIMARY KEY (special_request_id);
ALTER TABLE hotel_operations.maintenance_requests ADD CONSTRAINT maintenance_request_pk PRIMARY KEY (maintenance_request_id);
ALTER TABLE hotel_operations.work_orders ADD CONSTRAINT work_order_pk PRIMARY KEY (work_order_id);

ALTER TABLE hotel_operations.rooms ADD CONSTRAINT property_has_room
  FOREIGN KEY (property_id) REFERENCES hotel_operations.properties (property_id);
ALTER TABLE hotel_guest_services.reservations ADD CONSTRAINT guest_booked_reservation
  FOREIGN KEY (guest_id) REFERENCES hotel_guest_services.guests (guest_id);
ALTER TABLE hotel_guest_services.stays ADD CONSTRAINT reservation_resulted_in_stay
  FOREIGN KEY (reservation_id) REFERENCES hotel_guest_services.reservations (reservation_id);
ALTER TABLE hotel_guest_services.stays ADD CONSTRAINT stay_assigned_room
  FOREIGN KEY (room_id) REFERENCES hotel_operations.rooms (room_id);
ALTER TABLE hotel_guest_services.folios ADD CONSTRAINT stay_has_folio
  FOREIGN KEY (stay_id) REFERENCES hotel_guest_services.stays (stay_id);
ALTER TABLE hotel_guest_services.special_requests ADD CONSTRAINT reservation_has_special_request
  FOREIGN KEY (reservation_id) REFERENCES hotel_guest_services.reservations (reservation_id);
ALTER TABLE hotel_operations.maintenance_requests ADD CONSTRAINT stay_triggered_maintenance_request
  FOREIGN KEY (stay_id) REFERENCES hotel_guest_services.stays (stay_id);
ALTER TABLE hotel_operations.work_orders ADD CONSTRAINT maintenance_request_tracks_work_order
  FOREIGN KEY (maintenance_request_id) REFERENCES hotel_operations.maintenance_requests (maintenance_request_id);
