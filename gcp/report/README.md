# Data Studio report ("Hotel performance and service")

`report_spec.json` specifies the GCP version of the two-page report in `fabric/report/` and `databricks/build_dashboard.py`:

- **Performance & bookings** (`page_exec`): 9 visuals
- **Operations & service** (`page_service`): 10 visuals

The spec lists every visual with its Fabric visual ID, chart type, dimensions, metrics, sort and filters. Each field is mapped to a `hotel_semantic` view and to a `measures.json` measure.

The spec also defines the following:
- **Data sources:** 7. Six are the semantic views as BigQuery TABLE sources. The seventh is a `service_status` custom query.
- **Calculated fields:** ratio measures such as OCC, ADR, RevPAR, ALOS, Cancellation Rate and Maintenance Response Hours are calculated fields of the form `SUM(numerator)/SUM(denominator)`, so they re-aggregate correctly under filters.
- **Controls:** date range, property, region, channel and currency. These are GCP additions, flagged as such, because the Fabric and Databricks reports have no slicers.

Revenue fields are summed in each property's own currency. Never label them USD; filter by currency to get a single-currency figure.

```bash
gcp/.venv/bin/python gcp/report/report.py validate   # check fields/views/measures and visual counts (9 + 10)
gcp/.venv/bin/python gcp/report/report.py link       # print a Linking API URL
```

## Why the build is manual

Data Studio (Looker Studio) has no general API for creating reports or visuals. The [Linking API](https://developers.google.com/looker-studio/integrate/linking-api) can only open the report editor with BigQuery data sources preconfigured. `report.py link` builds that URL:
- base URL `https://datastudio.google.com/reporting/create`
- `ds.<alias>.connector=bigQuery`, `type=TABLE` (or `CUSTOM_QUERY` with `sql`), `projectId`, `datasetId`, `tableId`
- `r.reportName`

Without a template `c.reportId` the report opens blank, so the visuals are built by hand.

## Build steps

1. Run `report.py link`, open the URL while signed in, and click **Edit and share** so the 7 data sources are added.
2. Add the calculated fields from `calculated_fields` to their data sources.
3. Create the two pages, then add each visual from `pages[].visuals[]` in order, using the chart type, dimensions, metrics, sort and filters given there.
4. Add the `controls` (optional GCP additions) and set the default date range to the full data range, so the totals match `gcp/semantic/results/reconciliation.md`.
5. Check the scorecards against the reconciliation values. For example, OCC is 73.26%, Completed Stay Count is 117,539 and Restaurant Covers is 115,434.

Nothing was created in Data Studio as part of this build; the report exists only as this spec.
