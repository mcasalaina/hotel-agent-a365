# Hotel data estate on Google Cloud: monthly and three-month cost estimate

This estimates what the like-for-like Google Cloud design in
[gcp-like-for-like-migration.md](gcp-like-for-like-migration.md) would cost at list price. Nothing was
provisioned. Prices are USD list prices read from Google's public pricing pages on **2026-12-15**.
The Cloud Billing Catalog API was not used because it needs a project and an API key.

**Region:** `us-east4` (Northern Virginia), the closest Google region to Azure East US 2. Where a
service has no regional price, the global price is used and marked.

**Window:** the three months are assumed to be **January to March 2027**, after the build. This
matters because two promotions end at the turn of the year (section 4).

## 1. Usage assumptions

| # | Assumption | Basis |
| --- | --- | --- |
| A1 | Data: 2,008,297 rows, 167 MB CSV, 95 documents (380 KB). About 0.5 GiB in BigQuery including aggregates, audit rows and 7 days of time travel | Measured run of `scripts/generate_hotel_data.py --scale full` |
| A2 | 5 named users, a few hours of interactive use per week each | Brief |
| A3 | Nightly refresh: aggregates, validation and forecast retrain (30 runs a month) | Brief; Fabric `HotelAggregateRefresh` |
| A4 | Data agent: 300 questions a month expected (100 low, 1,000 high); 20,000 input and 2,000 output data tokens per question expected (15k/1.5k low, 40k/4k high) | Estimate. Schema, instructions and verified queries dominate input tokens |
| A5 | Queries scan about 0.2 TiB a month expected (0.05 low, 3 high), mostly the 10 MB-per-table minimum | Estimate from table sizes |
| A6 | Servicing agent: 300 conversations x 5 turns x 10,000 input / 1,000 output tokens on a Gemini Flash-class model expected; high case uses Claude Sonnet 5.5 at 1,000 x 6 turns x 12k/1.2k | Estimate |
| A7 | Agent Runtime active 40 hours a month expected at 1 vCPU / 2 GiB (idle between turns is not billed); high case runs all month | Estimate |
| A8 | Voice: 60 minutes of Live API audio a month expected (15 low, 600 high), about 32 audio tokens per second each way | Estimate; token rate not confirmed in the pricing page |
| A9 | BigQuery on-demand for queries (no reservation) in low and expected cases. High case adds an Enterprise autoscaling reservation, 50 slots for 20 hours, in case agent-generated GQL needs one (doc conflict, see migration doc 4.4) | Docs |
| A10 | No paid support plan, no committed-use discounts, no network egress beyond free tiers | Assumption |
| A11 | Data is regenerated from the deterministic generator and loaded from Cloud Storage. One-time movement cost is effectively $0 (Storage Transfer Service has no service charge; 170 MB of Azure egress is inside Azure's free monthly allowance) | [STS pricing](https://cloud.google.com/storage-transfer/pricing) |
| A12 | Looker list price is not published. The Looker line is a **planning assumption** of $3,000–$5,000 a month on an annual contract. Replace it with a quote | [Looker pricing](https://cloud.google.com/looker/pricing) says "call sales" |

## 2. Line items (per month)

| Line item | Unit price (us-east4 unless noted) | Quantity assumed | Low | Expected | High | Source |
| --- | --- | --- | ---: | ---: | ---: | --- |
| BigQuery storage | $0.023/GiB-month active logical; first 10 GiB free | 0.5 GiB | 0.00 | 0.00 | 0.00 | [BigQuery pricing](https://cloud.google.com/bigquery/pricing) |
| BigQuery queries, on-demand | $6.25/TiB; first 1 TiB/month free; 10 MB minimum per table | A5 | 0.00 | 0.00 | 12.50 | same |
| BigQuery Enterprise reservation (high only) | $0.06/slot-hour PAYG; 50-slot minimum | 50 slots x 20 h | 0.00 | 0.00 | 60.00 | same |
| BigQuery ML `ARIMA_PLUS` training + `ML.FORECAST` | $312.50/TiB training (bytes x candidate models); prediction in query price | 30 trains x 10 MB x 20 candidates (high 50 MB x 42) | 0.24 | 1.79 | 18.78 | [BQML pricing](https://cloud.google.com/bigquery/pricing#bigquery-ml-pricing) |
| `AI.FORECAST` (TimesFM 2.5) comparator | Billed at the BQML prediction rate | Inside query free tier | 0.00 | 0.00 | 0.00 | [AI.FORECAST](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/bigqueryml-syntax-ai-forecast) |
| Cloud Storage Standard | $0.023/GiB-month; Class A $0.05 and Class B $0.004 per 10,000 ops | ~1 GiB + a few thousand ops | 0.03 | 0.05 | 0.25 | [Storage pricing](https://cloud.google.com/storage/pricing) |
| Knowledge Catalog | $0.100232/DCU-hour premium (quality, profiling, lineage parsing); ~$2/GiB-month metadata | 5–30 DCU-hours of scans | 0.50 | 3.00 | 20.00 | [Knowledge Catalog pricing](https://cloud.google.com/products/knowledge-catalog/pricing) |
| Dataform / BigQuery pipelines | No charge beyond BigQuery | — | 0.00 | 0.00 | 0.00 | [Dataform pricing](https://cloud.google.com/dataform/pricing) |
| Cloud Scheduler | $0.10/job per 31 days; 3 jobs free | 5 jobs | 0.00 | 0.20 | 0.20 | [Scheduler pricing](https://cloud.google.com/scheduler/pricing) |
| BigQuery Studio notebook runtime | $0.181124/hour default runtime | 4 / 10 / 40 hours | 0.72 | 1.81 | 7.24 | [BigQuery pricing](https://cloud.google.com/bigquery/pricing) |
| Serverless for Apache Spark (high only, if PySpark is kept) | $0.067572/DCU-hour standard; 12 DCU minimum while running | 30 x 20 min + 20 x 5 min | 0.00 | 0.00 | 9.46 | [Spark pricing](https://cloud.google.com/products/managed-service-for-apache-spark/pricing) |
| Data Cloud agent tokens (data agent) | $3 per 1M input, $20 per 1M output data tokens | A4 | 7.50 | 30.00 | 200.00 | [Data agents pricing](https://cloud.google.com/products/data-agents/pricing) |
| Data Studio Pro (Option A report) | $9/user/project/month | 5 users, 1 project | 0.00 | 45.00 | 45.00 | [Data Studio](https://cloud.google.com/data-studio) |
| **Data estate subtotal (Option A)** | | | **8.99** | **81.85** | **373.43** | |
| Agent Runtime | $0.085/vCPU-hour, $0.009/GiB-hour (no region split shown) | A7 | 1.03 | 4.12 | 75.19 | [Agent Platform pricing](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing) |
| Model tokens, servicing agent | Gemini 3.8 Flash $1.50/$7.50 per 1M (global, from 2027-01-01); Claude Sonnet 5.5 $2/$10 per 1M (regional) | A6 | 7.20 | 33.75 | 216.00 | [Model Garden](https://cloud.google.com/model-garden/pricing), [partner models](https://cloud.google.com/model-garden/partner-models/pricing) |
| Gemini Live API audio | $3 per 1M input, $12 per 1M output audio tokens (non-global) | A8 | 0.43 | 1.73 | 17.28 | [Model Garden](https://cloud.google.com/model-garden/pricing) |
| Grounding with Google Search | 5,000 queries/month free, then $14/1,000 | < 5,000 | 0.00 | 0.00 | 0.00 | same |
| Agent Search (95 documents) | $1.50 Standard / $4 Enterprise per 1,000 queries, +$4/1,000 for advanced generative answers; 10,000 queries/month and 10 GiB index free | < 10,000 queries; high adds 3,000 with generative answers | 0.00 | 0.00 | 24.00 | [Agent Search pricing](https://cloud.google.com/generative-ai-app-builder/pricing) |
| Cloud Run (web and voice proxy, MCP Toolbox) | $0.000024/vCPU-s, $0.0000025/GiB-s, $0.40/1M requests; 180k vCPU-s, 360k GiB-s, 2M requests free | Inside free tier; high keeps one warm instance | 0.00 | 0.00 | 15.00 | [Cloud Run pricing](https://cloud.google.com/run/pricing) |
| Logging, Monitoring, Secret Manager | 50 GiB logs, 150 MiB metrics, 6 secret versions free | Inside free tiers | 0.00 | 0.00 | 5.00 | [Observability](https://cloud.google.com/products/observability/pricing), [Secret Manager](https://cloud.google.com/secret-manager/pricing) |
| Workforce Identity Federation (Entra ID) | No charge | — | 0.00 | 0.00 | 0.00 | [WIF](https://docs.cloud.google.com/iam/docs/workforce-sign-in-pingfederate) |
| Gemini Enterprise seats | Enterprise from $30/seat/month; Team Standard from $20; Team Premium from $100; PAYG $0 seat fee plus usage | 5 seats (low: trial or PAYG; high: Team Premium) | 0.00 | 150.00 | 500.00 | [Gemini for business](https://cloud.google.com/gemini) |
| **Total, Option A (Data Studio Pro)** | | | **17.65** | **271.45** | **1,225.90** | |
| Looker (Option B), replaces Data Studio Pro | No public price; annual contract; includes 10 Standard and 2 Developer users | A12 | 3,000.00 | 4,000.00 | 5,000.00 | [Looker pricing](https://cloud.google.com/looker/pricing) |
| **Total, Option B (Looker)** | | | **3,017.65** | **4,226.45** | **6,180.90** | |

Option B total = Option A total - Data Studio Pro + Looker. The low case drops Data Studio Pro
because the free Data Studio is enough for a two-page report with viewer's credentials.

## 3. One month and three months

| Scenario | Low | Expected | High |
| --- | ---: | ---: | ---: |
| Data estate only, Option A (comparable to the Fabric and Databricks data estates) | $8.99 | $81.85 | $373.43 |
| Data estate only, three months | $26.97 | $245.55 | $1,120.29 |
| **All-in, Option A (Data Studio Pro), one month** | **$17.65** | **$271.45** | **$1,225.90** |
| **All-in, Option A, three months (Jan–Mar 2027)** | **$52.96** | **$814.34** | **$3,677.70** |
| All-in, Option B (Looker), one month | $3,017.65 | $4,226.45 | $6,180.90 |
| All-in, Option B, three months | $9,052.96 | $12,679.34 | $18,542.70 |
| Option B as actually contracted (12-month Looker commitment) | $36,053 | $48,679 | $63,543 |

The last row is the Looker assumption x 12 plus three months of the other Option A lines (without Data Studio Pro).
Looker is sold on annual contracts, so a three-month Looker trial is not something to budget as
three monthly payments.

What drives the expected case: Gemini Enterprise seats ($150), Data Studio Pro ($45), model tokens
($34) and data agent tokens ($30). BigQuery itself stays inside its free tier at this data size.

## 4. Free tiers and promotions

| Item | Terms | Ends | Effect on the estimate |
| --- | --- | --- | --- |
| Data Cloud agents (data agent, Data Engineering Agent, Data Science Agent) | Free trial | **2026-12-31** | Billed from January; included in all three months |
| Looker Conversational Analytics | Promotional access; pooled allocations then $3/$20 per 1M tokens overage | **2027-01-31** | Only affects Option B; overage not modeled |
| Gemini 3.8 Flash introductory price | $0.75/$3.75 per 1M | **2026-12-31** | Estimate uses the post-promotion $1.50/$7.50 |
| Google Cloud Free Trial | $300 credit for 90 days, new customers | 90 days from sign-up | Not applied. It would cover most of Option A expected spend if a new account were used |
| Gemini Team Standard trial | 30 days, up to 5 seats | 30 days | Used only in the low case |
| BigQuery free tier | 10 GiB storage and 1 TiB queries per billing account per month | Ongoing | Covers storage and queries in low and expected |
| Knowledge Catalog | 100 DCU-hours standard processing; 1 MiB metadata | Ongoing | Premium scans are not covered |
| Cloud Run, Logging, Scheduler, Agent Search, Search grounding | Monthly free allowances (see table) | Ongoing | Keep those lines at $0 expected |
| TimesFM 3.0 in `AI.FORECAST` | $0.05/$0.20 per 1M tokens; Google lists 2026-12-14 as the target enforcement date | Preview | Not used; TimesFM 2.5 is the default |

## 5. Context: Fabric and Databricks

These are for orientation only. The Fabric line is a list price; the Databricks line is the
sibling branch's estimate and is still pending live billing data.

| Platform | Data estate cost basis | Month | Three months |
| --- | --- | ---: | ---: |
| Fabric | F2 capacity, $0.18/CU-hour in East US 2 ([Azure Retail Prices API](https://prices.azure.com/api/retail/prices?$filter=serviceName%20eq%20%27Microsoft%20Fabric%27%20and%20armRegionName%20eq%20%27eastus2%27), read 2026-12-15) x 2 CU x 730 h, pay-as-you-go, always on. Pausing nightly lowers it. Power BI viewers on F2 need Pro licenses (not included) | $262.80 | $788.40 |
| Azure Databricks | 2X-Small serverless SQL warehouse with 5-minute auto-stop, serverless jobs, storage. **Pending:** replace with actual DBU and storage usage from the migration branch | ~$35–70 | ~$105–210 |
| Google Cloud | Data estate only, Option A, expected (range $8.99–$373.43) | $81.85 | $245.55 |

The three are not fully like-for-like: Fabric's F2 is a fixed capacity, and Fabric's Data Agent
and Copilot usage draw from it, while Google bills data agent tokens and Gemini Enterprise seats
separately, and Databricks bills SQL warehouse DBUs (Genie usage by people is free until
2027-01-31).

## 6. Not included

- Engineering time to rewrite 21 DAX measures, the report, the four write actions and the data
  agent context.
- Paid Google Cloud support, committed-use discounts, Flexible Savings Plans.
- Looker Conversational Analytics overage after 2027-01-31.
- Microsoft-side costs that stay if the Foundry agent is kept and only the data estate moves.
- Taxes and currency conversion.

## Sources

All accessed 2026-12-15:
[BigQuery](https://cloud.google.com/bigquery/pricing),
[Cloud Storage](https://cloud.google.com/storage/pricing),
[Knowledge Catalog](https://cloud.google.com/products/knowledge-catalog/pricing),
[Dataform](https://cloud.google.com/dataform/pricing),
[Cloud Scheduler](https://cloud.google.com/scheduler/pricing),
[Workflows](https://cloud.google.com/workflows/pricing),
[Serverless for Apache Spark](https://cloud.google.com/products/managed-service-for-apache-spark/pricing),
[Data Cloud agents](https://cloud.google.com/products/data-agents/pricing),
[Gemini in BigQuery](https://cloud.google.com/products/gemini/pricing),
[Data Studio](https://cloud.google.com/data-studio),
[Looker](https://cloud.google.com/looker/pricing),
[Gemini for business](https://cloud.google.com/gemini),
[Gemini Enterprise editions](https://docs.cloud.google.com/gemini/enterprise/docs/editions),
[Agent Platform](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing),
[Model Garden](https://cloud.google.com/model-garden/pricing),
[partner models](https://cloud.google.com/model-garden/partner-models/pricing),
[Agent Search](https://cloud.google.com/generative-ai-app-builder/pricing),
[Cloud Run](https://cloud.google.com/run/pricing),
[Observability](https://cloud.google.com/products/observability/pricing),
[Secret Manager](https://cloud.google.com/secret-manager/pricing),
[Storage Transfer Service](https://cloud.google.com/storage-transfer/pricing),
[Free tier and trial](https://cloud.google.com/free/docs/free-cloud-features),
[Cloud Billing Catalog API](https://cloud.google.com/billing/v1/how-tos/catalog-api).
