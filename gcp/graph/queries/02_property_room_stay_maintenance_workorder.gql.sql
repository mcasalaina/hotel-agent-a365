-- GQL: Property -> Room <- Stay -> MaintenanceRequest -> WorkOrder
-- (the ontology has no direct Room -> MaintenanceRequest edge; the path goes through the Stay).
GRAPH `{{project}}.{{sem}}.{{graph}}`
MATCH (p:Property)-[:PropertyHasRoom]->(rm:Room)<-[:StayAssignedRoom]-(s:Stay)
      -[:StayTriggeredMaintenanceRequest]->(mr:MaintenanceRequest)
      -[:MaintenanceRequestTracksWorkOrder]->(wo:WorkOrder)
RETURN p.property_id, p.property_name, rm.room_number, s.stay_id,
       mr.maintenance_request_id, mr.request_type, wo.work_order_id, wo.priority, wo.status
ORDER BY p.property_id, mr.maintenance_request_id, wo.work_order_id
