-- Plain-SQL equivalent of 02_property_room_stay_maintenance_workorder.gql.sql.
SELECT p.property_id, p.name AS property_name, rm.room_number, s.stay_id,
       mr.maintenance_request_id, mr.request_type, wo.work_order_id, wo.priority, wo.status
FROM `{{project}}.{{ops}}.properties` AS p
JOIN `{{project}}.{{ops}}.rooms` AS rm ON rm.property_id = p.property_id
JOIN `{{project}}.{{svc}}.stays` AS s ON s.room_id = rm.room_id
JOIN `{{project}}.{{ops}}.maintenance_requests` AS mr ON mr.stay_id = s.stay_id
JOIN `{{project}}.{{ops}}.work_orders` AS wo ON wo.maintenance_request_id = mr.maintenance_request_id
ORDER BY p.property_id, mr.maintenance_request_id, wo.work_order_id
