-- GQL: Guest -> Reservation -> Stay -> Folio for one reservation (demo: RES-INSTAY).
GRAPH `{{project}}.{{sem}}.{{graph}}`
MATCH (g:Guest)-[:GuestBookedReservation]->(r:Reservation)-[:ReservationResultedInStay]->(s:Stay)-[:StayHasFolio]->(f:Folio)
WHERE r.reservation_id = 'RES-INSTAY'
RETURN g.guest_id, r.reservation_id, s.stay_id, f.folio_id, f.currency, f.balance
ORDER BY f.folio_id
