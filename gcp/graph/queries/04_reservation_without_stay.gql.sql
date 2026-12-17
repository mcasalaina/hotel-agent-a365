-- GQL: RES-FAMILY-2026 is a future reservation with no stay; expect zero rows.
GRAPH `{{project}}.{{sem}}.{{graph}}`
MATCH (r:Reservation {reservation_id: 'RES-FAMILY-2026'})-[:ReservationResultedInStay]->(s:Stay)
RETURN r.reservation_id, s.stay_id
