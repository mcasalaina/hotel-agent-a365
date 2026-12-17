# Ontology as a BigQuery property graph (`hotel_graph`)

`hotel_graph.sql` maps the Fabric ontology (`fabric/ontology/`, 10 EntityTypes and 8 RelationshipTypes) and the Databricks PK/FK model (`databricks/ontology.sql`) onto `CREATE PROPERTY GRAPH`.

The graph has 10 node tables: Property, Room, Guest, Reservation, Stay, Folio, Outlet, SpecialRequest, MaintenanceRequest and WorkOrder. Each node uses its entity key and label, and its properties are the DataBinding columns.

It has 8 edge tables:

| Edge | Source | Destination |
|---|---|---|
| PropertyHasRoom | Property | Room |
| GuestBookedReservation | Guest | Reservation |
| ReservationResultedInStay | Reservation | Stay |
| StayAssignedRoom | Stay | Room |
| StayHasFolio | Stay | Folio |
| ReservationHasSpecialRequest | Reservation | SpecialRequest |
| StayTriggeredMaintenanceRequest | Stay | MaintenanceRequest |
| MaintenanceRequestTracksWorkOrder | MaintenanceRequest | WorkOrder |

Outlet has no relationship in the source ontology, so it is an isolated node here too.

`queries/NN_*.gql.sql` contains the GQL traversals. Each one has an equivalent plain-SQL `NN_*.check.sql`:

1. guest → reservation → stay → folio
2. property → room ← stay → maintenance request → work order
3. the agent demo traversal: RES-INSTAY → guest, stay, maintenance request, work order
4. reservations without a stay

## Usage

```bash
gcp/.venv/bin/python gcp/graph/graph.py render            # -> gcp/graph/build/ (gitignored)
gcp/.venv/bin/python gcp/graph/graph.py create --dry-run  # bq --dry_run
gcp/.venv/bin/python gcp/graph/graph.py create            # CREATE PROPERTY GRAPH (fails if it already exists)
gcp/.venv/bin/python gcp/graph/graph.py verify            # counts + GQL-vs-SQL traversal comparison
```

## Outcome (BigQuery sandbox, no billing)

- `create --dry-run` and `create` both returned **ok**. The graph exists in `hotel_semantic` (`results/create*.json`).
- `verify` returned **ok**, and GQL queries ran in the sandbox (`results/verify.json`):
  - **Nodes:** GQL node counts equal the distinct table keys, with 0 null keys:
    - Folio 254,884
    - Guest 25,000
    - MaintenanceRequest 11,153
    - Outlet 60
    - Property 20
    - Reservation 268,906
    - Room 2,300
    - SpecialRequest 37,808
    - Stay 254,884
    - WorkOrder 11,153
  - **Edges:** GQL edge counts equal the table rows, with 0 orphan or null endpoints:
    - GuestBookedReservation 268,906
    - MaintenanceRequestTracksWorkOrder 11,153
    - PropertyHasRoom 2,300
    - ReservationHasSpecialRequest 37,808
    - ReservationResultedInStay 254,884
    - StayAssignedRoom 254,884
    - StayHasFolio 254,884
    - StayTriggeredMaintenanceRequest 11,153
  - **Traversals:** All 4 GQL result sets equal their plain-SQL checks, with row counts 1, 11,153, 1 and 0. Full result sets are compared, and the JSON keeps a 5-row sample.
- BigQuery's Aug 2026 release note says new users need an Enterprise or Enterprise Plus reservation for graph processing. That did not block this project on the run date. Expect it to apply elsewhere.
