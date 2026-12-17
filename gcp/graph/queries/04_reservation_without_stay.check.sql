-- Plain-SQL equivalent of 04_reservation_without_stay.gql.sql (expect zero rows).
SELECT r.reservation_id, s.stay_id
FROM `{{project}}.{{svc}}.reservations` AS r
JOIN `{{project}}.{{svc}}.stays` AS s ON s.reservation_id = r.reservation_id
WHERE r.reservation_id = 'RES-FAMILY-2026'
