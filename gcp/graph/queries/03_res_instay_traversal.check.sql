-- Plain-SQL equivalent of 03_res_instay_traversal.gql.sql.
SELECT g.guest_id, r.reservation_id, s.stay_id, mr.maintenance_request_id, wo.work_order_id
FROM `{{project}}.{{svc}}.reservations` AS r
JOIN `{{project}}.{{svc}}.guests` AS g ON g.guest_id = r.guest_id
JOIN `{{project}}.{{svc}}.stays` AS s ON s.reservation_id = r.reservation_id
JOIN `{{project}}.{{ops}}.maintenance_requests` AS mr ON mr.stay_id = s.stay_id
JOIN `{{project}}.{{ops}}.work_orders` AS wo ON wo.maintenance_request_id = mr.maintenance_request_id
WHERE r.reservation_id = 'RES-INSTAY'
ORDER BY mr.maintenance_request_id, wo.work_order_id
