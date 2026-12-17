-- GQL: the agent demo traversal RES-INSTAY -> guest, stay, maintenance request, work order
-- (expected GST-000006, STY-0000002, MR-HVAC, WO-HVAC).
GRAPH `{{project}}.{{sem}}.{{graph}}`
MATCH (g:Guest)-[:GuestBookedReservation]->(r:Reservation {reservation_id: 'RES-INSTAY'})
      -[:ReservationResultedInStay]->(s:Stay)
      -[:StayTriggeredMaintenanceRequest]->(mr:MaintenanceRequest)
      -[:MaintenanceRequestTracksWorkOrder]->(wo:WorkOrder)
RETURN g.guest_id, r.reservation_id, s.stay_id, mr.maintenance_request_id, wo.work_order_id
ORDER BY mr.maintenance_request_id, wo.work_order_id
