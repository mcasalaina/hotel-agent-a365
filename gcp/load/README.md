# BigQuery load and parity validation

`bq_loader.py` loads the full synthetic hotel estate into BigQuery. It then proves that
the result matches the generator output, and therefore the live Fabric and Databricks
tables, row for row. It uses only the `bq` CLI and the Python standard library. It also
runs on a **BigQuery sandbox** project, which has no billing account.

| Path | Contents |
|---|---|
| `gcp/load/bq_loader.py` | CLI with the subcommands `datasets`, `stage`, `load`, `views`, `aggregates`, `validate` and `reset` |
| `gcp/load/bq_specs.py` | The 28 table specs, parsed from `SOURCE_TABLE_SPECS` in `fabric/notebooks/initial_load.ipynb` so the Fabric contract stays the single source of truth. Also holds dataset membership, keys, clustering, the 7 shortcuts, 8 ontology FKs, 7 load FKs and the 6 aggregates |
| `gcp/load/local_expectations.py` | Stage checks, plus expected counts, measures and row fingerprints computed in Python from the CSVs |
| `gcp/sql/tables.sql` | The `SELECT` for each of the 28 tables over the staged CSVs, including derived tables and technical mutation columns |
| `gcp/sql/aggregates.sql` | The 6 `agg_*` aggregates, ported from `fabric/notebooks/aggregate_refresh.ipynb` and `databricks/aggregate_refresh.py` to GoogleSQL |
| `gcp/sql/shortcut_views.sql` | The `ops_*` view template, equivalent to a Fabric OneLake shortcut |
| `gcp/sql/integrity_checks.sql` | Row count, primary key, foreign key and row-fingerprint templates |
| `gcp/sql/validation.sql` | 26 business checks ported from `fabric/notebooks/validation.ipynb` |
| `gcp/sql/measures.sql` | Headline measures computed from the aggregates |

The SQL files use `-- @kind name` section headers and `${placeholder}`s, which the CLI
renders with `string.Template`. Every identifier is validated before rendering. The
project ID and dataset names come from `gcp/config.json`, which you can override with
`--config`. They are never hardcoded.

## Prerequisites

1. Create the config: `cp gcp/config.example.json gcp/config.json`. Then fill in
   `project_id` and `bigquery_location`, and optionally rename the datasets.
2. Authenticate the `bq` CLI with an account that has BigQuery Data Editor and Job User on
   the project.
3. Generate the data. The output is gitignored, about 2.0M rows and about 167 MB:

   ```bash
   python scripts/generate_hotel_data.py --scale full --output data/generated
   ```

4. Run the CLI from the repo root with `python gcp/load/bq_loader.py ...`. It needs
   Python 3.10 or later and has no third-party dependencies. pytest is only needed for
   the unit tests.

## Commands

Global flags go before the subcommand:

- `--config` (default `gcp/config.json`).
- `--data-dir` (default `data/generated`).
- `--verbose`, which echoes every `bq` command.

`--target prod` uses `datasets.operations` and `datasets.guest_services`. `--target test`
uses the `test_*` datasets, built from the same specs and SQL.

```bash
python gcp/load/bq_loader.py datasets --target all     # create the 4 datasets (idempotent)
python gcp/load/bq_loader.py stage                      # sha256/count/header vs manifest.json
python gcp/load/bq_loader.py load --target prod         # stage check + load the 28 tables
python gcp/load/bq_loader.py views --target prod        # 7 ops_* shortcut views
python gcp/load/bq_loader.py aggregates --target prod   # 6 agg_* tables (CREATE OR REPLACE)
python gcp/load/bq_loader.py validate --target prod --json-out validate.json
python gcp/load/bq_loader.py reset --target test \
    --confirm hotel_test_operations --confirm hotel_test_guest_services
```

**`datasets`** creates the operations and guest-services datasets in `bigquery_location`.
Each gets a description and the labels `app`, `source`, `layer` and `env`.

**`stage`** checks that `manifest.json` lists exactly the 23 CSV-backed tables. For each
CSV it then checks the SHA-256, row count and header against the spec.

**`load`** has these steps:

1. Runs `stage`.
2. Runs `bq load` on each CSV into `_stg_<table>` with an explicit schema. Four loads run
   in parallel.
3. Runs `CREATE TABLE ... AS SELECT` for each of the 28 tables. Each table has explicit
   typed columns, `NOT NULL`, `NUMERIC(p,s)`, column descriptions from
   `fabric/data-agent/schema-descriptions.json`, `CLUSTER BY` on property and date keys,
   and a table description and labels.
4. Drops the staging tables.

The command refuses to run if any target table already exists, unless you pass
`--replace`, which switches to `CREATE OR REPLACE`. The other flags are:

- `--correlation-id <uuid>` sets the load correlation ID that is written to the technical
  columns. The default is a new UUID.
- `--partition` adds `PARTITION BY` on the date tables. See the sandbox limits below.
- `--concurrency` sets the number of parallel loads.

The derived tables are:

- `rate_plans`, `reservation_guests` and `room_assignments`.
- `adjustments`, which is the adjustment rows of `folio_transactions`.
- `action_sagas`, which is empty.

The technical columns (`record_version`, `last_modified_at`, and so on) mirror the
Fabric initial load.

**`views`** runs `CREATE OR REPLACE VIEW <guest_services>.ops_<table>` for the 7
operations tables that guest services reads through shortcuts in Fabric.

**`aggregates`** runs `CREATE OR REPLACE TABLE ... AS SELECT` for the 6 aggregates. They
read operations data through the `ops_*` views, as Fabric does.

**`validate`** exits 1 on any failure. It runs 148 checks:

| Group | Checks | Rule |
|---|---:|---|
| `rows:` | 41 | Counts for the 28 tables, 6 aggregates and 7 views. Expected counts come from the manifest, or are computed from the CSVs for derived tables and aggregates |
| `pk:` | 34 | No duplicate or NULL primary keys in the 28 tables and 6 aggregates |
| `fk:` / `load_fk:` | 8 + 7 | No orphans for the 8 ontology relationships (`databricks/ontology.sql`) or the 7 load-time relationships |
| `business:` | 26 | Fabric validation notebook checks: temporal-boundary classification, Maria Garcia coherence, null confirmation and idempotency keys, room, property and currency consistency, date coverage, folio reconciliation, fixture presence, and the in-stay and family-reservation scenarios |
| `hash:` | 23 | Order-independent content fingerprint of every CSV-backed table: the XOR of the first 60 bits of the SHA-256 of each canonical row. It is computed in GoogleSQL and independently in Python from the CSV, so it proves every value in every row matches |
| `measure:` | 9 | Completed stays, OCC, room revenue, disputes, requests, covers, future bookings, booked revenue and maintenance. Each must equal the Python computation and, where recorded, the `databricks/README.md` "Verified parity" figure |

**`reset`** drops both datasets of a target and rebuilds them with `datasets`, `load`,
`views` and `aggregates`. It refuses to run unless you pass `--confirm` with both dataset
names.

## Sandbox (no billing account) limits

| Limit | Effect and how the loader handles it |
|---|---|
| No DML, streaming or Data Transfer Service | `INSERT`/`UPDATE`/`DELETE`/`MERGE` fail with *"Billing has not been enabled for this project... DML queries are not allowed in the free tier."* The loader never uses DML: every table is built by `bq load` plus `CREATE [OR REPLACE] TABLE AS SELECT`. Write-back actions such as confirmations and sagas need billing before agents can mutate rows |
| Tables, views and partitions expire after 60 days (the dataset default expiration is 5,184,000,000 ms) | Every command is rerunnable. After expiry, or once billing is linked, run `datasets`, then `load --replace` (or `reset`), `views` and `aggregates`. After billing is linked, remove the default expiration with `bq update --default_table_expiration 0 <dataset>` and rebuild, because existing tables keep their expiration timestamp |
| Partitions older than 60 days expire | Partitioning is off by default, so 2025 history isn't silently dropped. Use `--partition` only after billing is linked. `CREATE OR REPLACE` can't change a partition spec, so use `reset` |
| 10 GiB storage and 1 TiB of query per month | One target stores about 0.24 GiB, so prod and test together use about 0.5 GiB. A full `validate` scans each table only a few times, well within the free query tier |

## Verified run

This run was on 2026-12-16 against the sandbox project in `us-east4`, for both the
`prod` and `test` targets. Each target took about 3 to 5 minutes, and `validate` passed
148 of 148 checks on each. Every observed count below equals the expected count from the
generator manifest, or from the CSVs for derived tables:

| Operations table | Rows | Guest services table | Rows |
|---|---:|---|---:|
| properties | 20 | guests | 25,000 |
| room_types | 80 | reservations | 268,906 |
| rooms | 2,300 | reservation_guests | 268,906 |
| amenities | 8 | stays | 254,884 |
| property_amenities | 150 | room_assignments | 254,884 |
| daily_inventory | 31,680 | restaurant_reservations | 35,000 |
| daily_rates | 31,680 | folios | 254,884 |
| property_daily_metrics | 7,920 | folio_transactions | 778,719 |
| outlets | 60 | payments | 254,884 |
| rate_plans | 20 | adjustments | 14,067 |
| maintenance_requests | 11,153 | billing_disputes | 2,005 |
| work_orders | 11,153 | special_requests | 37,808 |
| | | action_confirmations / idempotency_records / audit_events | 1 / 1 / 1 |
| | | action_sagas | 0 |

The aggregate row counts were:

| Aggregate | Rows |
|---|---:|
| agg_property_kpis_daily | 7,920 |
| agg_booking_pace_daily | 31,006 |
| agg_restaurant_daily | 7,742 |
| agg_disputes_daily | 1,964 |
| agg_requests_daily | 27,438 |
| agg_maintenance_response_daily | 9,623 |

The measures match `databricks/README.md` exactly:

- 117,539 completed stays.
- OCC of 73.2625%.
- Room revenue of 2,787,383,441.99.
- 2,005 disputes and 37,808 requests.
- 115,434 covers and 141,634 future bookings.
- Booked revenue of 2,953,315,536.40.

## Tests

```bash
python -m pytest tests/unit/test_gcp_load.py -q
```

The tests run offline. They cover:

- Spec translation and the dataset split.
- Identifier validation.
- SQL rendering and placeholders.
- The DDL create and replace guards and partitioning.
- Stage checks.
- Fingerprint canonicalization.
- Check evaluation.
