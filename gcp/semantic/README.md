# Semantic layer (BigQuery `hotel_semantic`)

This is the GCP analog of the Fabric semantic model (`fabric/semantic-model/`) and the Databricks metric views (`databricks/metric_views.sql`). It contains GoogleSQL views, one per metric-view family, plus one table-valued function that evaluates every measure for a date range and an optional property.

| Object | Source family | Grain |
|---|---|---|
| `hotel_property_kpis` | occupancy / revenue (OCC, ADR, RevPAR, ALOS, Room Revenue, F&B, TRevPAR, Completed Stay Count, Dispute Rate) | property x service date |
| `hotel_booking_kpis` | bookings (Cancellation Rate, No Show Rate, Future Bookings, Booked Revenue) | property x check-in date x channel |
| `hotel_restaurant_kpis` | restaurant (Restaurant Reservations, Restaurant Covers) | property x outlet x service date |
| `hotel_dispute_kpis` | disputes (Disputes, Open Dispute Count, Total Dispute Amount) | property x opened date x dispute type |
| `hotel_request_kpis` | special requests (Requests, Open Request Count, Pending Reconciliation Request Count) | property x requested date x request type |
| `hotel_maintenance_kpis` | maintenance (Maintenance Response Minutes and Hours) | property x reported date x request type |
| `hotel_measures(start_date, end_date, property_id)` | all measures as one row (TVF); `NULL` arguments mean no filter | filter context |
| `hotel_measure_values` | `hotel_measures(NULL, NULL, NULL)`, the unfiltered chain-level values | chain |

`measures.json` maps each Fabric DAX measure to its GoogleSQL expression, its view, and its reference value with an absolute tolerance. It holds all 21 Fabric measures plus the two Databricks-only measures, Future Bookings and Booked Revenue.

Currency: Room Revenue, ADR, RevPAR and the dispute amounts sum the native folio and reservation currencies, exactly as Fabric and Databricks do. They are **mixed-currency totals and must never be labelled USD**. Food and Beverage Revenue and TRevPAR are intentionally `NULL`, mirroring Fabric's `BLANK()`, because the data contract has no F&B revenue fact.

## Usage

```bash
gcp/.venv/bin/python gcp/semantic/semantic.py render     # SQL -> gcp/semantic/build/ (gitignored)
gcp/.venv/bin/python gcp/semantic/semantic.py apply      # bq mk dataset (if needed) + CREATE OR REPLACE VIEW/FUNCTION
gcp/.venv/bin/python gcp/semantic/semantic.py reconcile  # -> results/reconciliation.{json,md}
```

All names come from `gcp/config.json`, using `project_id`, `location` and the three dataset names. The SQL templates in `sql/views/` use `{{project}}`, `{{ops}}`, `{{svc}}` and `{{semantic}}` placeholders. The CLI uses the `bq` CLI and the Python standard library only.

## Outcome (BigQuery sandbox, no billing)

- `apply` created dataset `hotel_semantic` (us-east4), the six views, the `hotel_measures` TVF and the `hotel_measure_values` view. All of these are DDL, so they work in the sandbox.
- `reconcile` returned exit 0, with every measure PASS or self-check pass. See `results/reconciliation.md`.
  - Measures with a published Fabric or Databricks reference are compared within their tolerance.
  - Measures with no published reference are recomputed independently from the base tables. The result is listed as "self-check pass" when both computations agree.
- Smoke test of the filtered TVF: `hotel_measures(DATE '2026-10-01', DATE '2026-10-31', <first property>)` returned OCC 0.7856, Room Revenue 916,452.12, Future Bookings 0 and Requests 107.
