# Knowledge Catalog (Dataplex Universal Catalog) metadata

| File | Contents |
|---|---|
| `glossary.json` | Glossary `hotel-glossary` (location `global`), plus related-term pairs. It has 3 categories (Entities, Measures, Concepts) and 26 terms: the 10 ontology entities, 12 key measures (the OCC, ADR, RevPAR, ALOS and TRevPAR terms spell out each acronym) and 4 concepts (source currency, service date, business date and pending reconciliation). |
| `aspect_types/hotel-pii.json` | `contains_pii` (bool, required), `pii_category` (enum NONE/NAME/CONTACT/LOCATION/CONSENT/FINANCIAL) and `handling` |
| `aspect_types/hotel-certified.json` | `certified` (bool, required), `status` (enum CERTIFIED/PROVISIONAL/DEPRECATED), `parity_source` and `notes` |
| `aspects.json` | 14 aspect values. PII aspects go on `guests` (the table and its email, name, country and consent columns) and on `payments`. Certified aspects go on the 6 semantic views and `hotel_measure_values`. |
| `entry_links.json` | 33 definition links from terms to BigQuery tables and columns |
| `apply_catalog.py` | Applier for the steps `aspect-types`, `glossary`, `related`, `links`, `aspects` and `descriptions`. See below. |

The applier uses these commands and endpoints:
- `gcloud dataplex aspect-types create`, plus `glossaries`, `glossaries categories` and `glossaries terms create`. Syntax was validated with `gcloud help`.
- REST `entryLinks` for related-term and definition links, sent to entry group `@bigquery` in us-east4. Glossary-term entries are in `@dataplex` in global.
- `gcloud dataplex entries update --update-aspects`, keyed `PROJECT.global.ASPECT_TYPE[@Schema.column]`.
- BigQuery `ALTER TABLE/COLUMN ... SET OPTIONS(description)` from `fabric/data-agent/schema-descriptions.json`.

```bash
gcp/.venv/bin/python gcp/catalog/apply_catalog.py --plan                 # print every command/request; no API calls
gcp/.venv/bin/python gcp/catalog/apply_catalog.py --validate-only        # --validate-only where gcloud supports it
gcp/.venv/bin/python gcp/catalog/apply_catalog.py                        # apply everything
gcp/.venv/bin/python gcp/catalog/apply_catalog.py --only descriptions --tables guests
```

Results go to `results/` with the project ID scrubbed.

## Outcome (project has no billing account)

- **Dataplex:** every call is billing-gated, including `--validate-only` and reads such as `entries lookup`.
  - `--validate-only` failed on all 3 calls (2 aspect types and the glossary).
  - The real apply failed on all 32 calls (2 aspect types, 1 glossary, 3 categories and 26 terms) with this error:

    ```
    Status code: 403. This API method requires billing to be enabled. Please enable billing on project #<project> by visiting https://console.developers.google.com/billing/enable?project=<project> then retry. ... reason: BILLING_DISABLED, service: dataplex.googleapis.com
    ```

  - The `related`, `links` and `aspects` steps were not run live, because their glossary and aspect-type prerequisites don't exist. Their `--plan` output is covered by unit tests. The BigQuery entry name format (`bigquery.googleapis.com/projects/P/datasets/D/tables/T` in `@bigquery`) is taken from the docs and has not been verified live.
- **BigQuery descriptions:** these work in the sandbox. I tested them on one table only, `hotel_guest_services.guests`, which got its table description and the column descriptions present in the source file (verified with `bq show`). Run without `--tables` to apply them to every table.

Once billing is enabled, run `apply_catalog.py` with no flags to apply everything.
