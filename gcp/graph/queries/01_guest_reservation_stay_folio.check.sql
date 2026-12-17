-- Plain-SQL equivalent of 01_guest_reservation_stay_folio.gql.sql.
SELECT g.guest_id, r.reservation_id, s.stay_id, f.folio_id, f.currency, f.balance
FROM `{{project}}.{{svc}}.guests` AS g
JOIN `{{project}}.{{svc}}.reservations` AS r ON r.guest_id = g.guest_id
JOIN `{{project}}.{{svc}}.stays` AS s ON s.reservation_id = r.reservation_id
JOIN `{{project}}.{{svc}}.folios` AS f ON f.stay_id = s.stay_id
WHERE r.reservation_id = 'RES-INSTAY'
ORDER BY f.folio_id
