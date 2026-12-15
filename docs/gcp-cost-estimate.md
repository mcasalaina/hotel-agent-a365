# Hotel estate on Google Cloud: monthly and three-month cost estimate

This estimates what the like-for-like Google Cloud design in
[gcp-like-for-like-migration.md](gcp-like-for-like-migration.md) would cost at list price. It covers
both halves of this repo:

- **Data estate:** the Fabric elements (lakehouses, semantic model, report, data agent,
  notebooks).
- **Agent estate:** the Microsoft Foundry and Agent 365 elements. These are the hosted agent with
  its own identity, Foundry IQ, Work IQ, Web IQ, Voice Live, the toolbox, evaluations and the
  supporting Azure resources. On Google, the agent becomes a Gemini Enterprise agent with its own
  identity.

Nothing was provisioned. Prices are USD list prices read from Google's public pricing pages on
**2026-12-15**. The Cloud Billing Catalog API was not used because it needs a project and an API
key.

**Region:** `us-east4` (Northern Virginia), the closest Google region to Azure East US 2. Where a
service has no regional price, the global price is used and marked.

**Window:** the three months are assumed to be **January to March 2027**, after the build. This
matters because several promotions end at the turn of the year (section 5).

## 1. Usage assumptions

| # | Assumption | Basis |
| --- | --- | --- |
| A1 | Data: 2,008,297 rows, 167 MB CSV, 95 documents (380 KB). About 0.5 GiB in BigQuery including aggregates, audit rows and 7 days of time travel | Measured run of `scripts/generate_hotel_data.py --scale full` |
| A2 | 5 named users, a few hours of interactive use per week each | Brief |
| A3 | Nightly refresh: aggregates, validation and forecast retrain (30 runs a month) | Brief; Fabric `HotelAggregateRefresh` |
| A4 | Data agent: 300 questions a month expected (100 low, 1,000 high); 20,000 input and 2,000 output data tokens per question expected (15k/1.5k low, 40k/4k high) | Estimate. Schema, instructions and verified queries dominate input tokens |
| A5 | Queries scan about 0.2 TiB a month expected (0.05 low, 3 high), mostly the 10 MB-per-table minimum | Estimate from table sizes |
| A6 | Servicing agent model: **Gemini 4 Hydrogen**, Google's current speed-and-efficiency model (GA, released 2026-11-12) and the documented upgrade from Gemini 3.8 Flash. It replaces the repo's older `gpt-5.4-mini` with a current model rather than an equivalent one. Output tokens include thinking, which Hydrogen defaults to HIGH. Expected: 1,500 model turns a month (300 conversations x 5 turns) at 10,000 input / 2,000 output tokens with `thinking_level` LOW. Low: 400 turns at 8k/1.2k, LOW. High: 6,000 turns at 12k/5k on the HIGH default | [Gemini 4 Hydrogen](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-hydrogen); estimate |
| A7 | Agent Runtime active 40 hours a month expected (10 low) at 1 vCPU / 2 GiB; idle time between turns is not billed. High runs all month | Estimate |
| A8 | Voice: 60 minutes of Live API audio a month expected (15 low, 600 high), 25 audio tokens per second, each minute billed as input and output | [Gemini 3.8 Live](https://docs.cloud.google.com/gemini/platform/models/guides/gemini-3-8-live) |
| A9 | BigQuery on-demand for queries (no reservation) in low and expected cases. High case adds an Enterprise autoscaling reservation, 50 slots for 20 hours, in case agent-generated GQL needs one (doc conflict, see migration doc 4.4) | Docs |
| A10 | No paid support plan, no committed-use discounts, no network egress beyond free tiers | Assumption |
| A11 | Data is regenerated from the deterministic generator and loaded from Cloud Storage. One-time movement cost is effectively $0 (Storage Transfer Service has no service charge; 170 MB of Azure egress is inside Azure's free monthly allowance) | [STS pricing](https://cloud.google.com/storage-transfer/pricing) |
| A12 | Looker list price is not published. The Looker line is a **planning assumption** of $3,000–$5,000 a month on an annual contract. Replace it with a quote | [Looker pricing](https://cloud.google.com/looker/pricing) says "call sales" |
| A13 | **Agent identity.** The repo's agent has its own Agent 365 agent user: an Entra agent ID, a mailbox and a Teams presence. On Google, the ADK agent runs on Agent Runtime with its own SPIFFE-based Agent Identity (an IAM principal). It is registered in Agent Registry and published to Gemini Enterprise. Agent Identity has no published price and is assumed $0. The agent is assumed not to consume a Gemini Enterprise seat (not verified) | [Agent identity](https://docs.cloud.google.com/gemini/platform/scale/runtime/agent-identity), [Agent Registry pricing](https://docs.cloud.google.com/agent-registry/pricing) |
| A14 | **Agent mailbox and chat presence.** Google's Outlook, Teams and Google Chat connectors act with the *authorizing user's* delegated permissions, not as the agent. For the agent to send mail and appear in chat as itself, it gets one Google Workspace account. Expected: Business Starter, flexible plan. High: Business Standard, flexible plan | [Workspace pricing](https://workspace.google.com/pricing.html), [Chat connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/gchat) |
| A15 | **Work IQ.** Reading Microsoft 365 mail, Teams and files uses the Gemini Enterprise Microsoft 365 connectors. A demo mailbox fits inside the indexing storage included with the seats ($5/GiB-month PAYG beyond it). Microsoft 365 licenses stay on the Microsoft bill and are not counted here | [PAYG and quotas](https://docs.cloud.google.com/gemini/enterprise/docs/quotas-and-pay-as-you-go-usage), [Outlook connector](https://docs.cloud.google.com/gemini/enterprise/docs/connectors/ms-outlook) |
| A16 | **Web IQ** is restricted to weather in this repo ([webiq-toolbox.md](webiq-toolbox.md)), so its equivalent is the Google Maps Platform Weather API: 10,000 free calls a month, then $0.15 per 1,000. Grounding with Google Search (5,000 free queries a month) is the general alternative | [Maps pricing](https://developers.google.com/maps/billing-and-pricing/pricing) |
| A17 | **Evaluations.** Each run covers the 20 classic interactions on 13 metrics, the rubric cases and an ASSERT pass: about 180 captured agent turns (token mix as in A6) and 530 judge calls (4,000 in / 600 out including thinking), all on Gemini 4 Hydrogen. Runs a month: 4 expected, 1 low, 12 high | `docs/hotel-classic-evals.md`, `docs/assert-evaluation.md`; estimate |
| A18 | **Networking.** The repo uses a VNet, a private endpoint and private DNS for the Agent 365 bridge. Expected: one Private Service Connect endpoint and one Cloud DNS zone. Low: public endpoints only. High: two endpoints plus Cloud NAT. The always-on Agent 365 bridge has no Google equivalent, because Gemini Enterprise calls Agent Runtime directly. The high case still keeps one warm Cloud Run instance | `infra/agent365-private-network.bicep`, `infra/agent365-bridge.bicep` |

## 2. Data estate line items (per month)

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
| **Data estate subtotal** | | | **8.99** | **36.85** | **328.43** | |

## 3. Agent estate line items: Foundry and Agent 365 equivalents (per month)

| Repo element (Azure) | Google Cloud line item | Unit price | Quantity assumed | Low | Expected | High | Source |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| Foundry hosted agent | Agent Runtime | $0.085/vCPU-hour, $0.009/GiB-hour (no region split shown) | A7 | 1.03 | 4.12 | 75.19 | [Agent Platform pricing](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing) |
| Agent 365 agent identity and blueprint | Agent Identity, Agent Registry, Agent Gateway | Identity: not published (A13). Registry: $0 to register and discover. Gateway: $0.085 per 15,000 calls | High: 6,000 gateway calls | 0.00 | 0.00 | 0.03 | [Registry pricing](https://docs.cloud.google.com/agent-registry/pricing), [Agent Platform pricing](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing) |
| `gpt-5.4-mini` deployment | Model tokens, Gemini 4 Hydrogen | $1.50 input / $7.50 output per 1M, Standard PayGo, global endpoint ($1.65/$8.25 in the `us` multi-region). Output includes thinking. No promotional price | A6 | 8.40 | 45.00 | 333.00 | [Model Garden pricing](https://cloud.google.com/model-garden/pricing) |
| Hosted agent conversation state | Sessions and Memory Bank | $0.30/GiB-month; $0.085 per 3M reads and per 1M writes; memory generation billed as model tokens | Memory generation on Hydrogen for 300 conversations at 5k/800 tokens (high 1,000 at 8k/1.5k) | 0.10 | 4.10 | 23.75 | [Agent Platform pricing](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing) |
| Foundry IQ (AI Search S1, semantic ranker, `text-embedding-3-small`) | Agent Search data store with metadata filters; embeddings included | $1.50/1,000 Standard queries; $4/1,000 advanced answers; 10,000 queries and 10 GiB index free per month | Expected: about 1,500 retrievals. High adds 3,000 advanced answers | 0.00 | 0.00 | 24.00 | [Agent Search pricing](https://cloud.google.com/generative-ai-app-builder/pricing) |
| Web IQ (weather only) | Maps Platform Weather API | 10,000 free calls a month, then $0.15 per 1,000 | Under 1,000 calls | 0.00 | 0.00 | 0.00 | [Maps pricing](https://developers.google.com/maps/billing-and-pricing/pricing) |
| Voice Live | Gemini Live API audio | $3 input, $12 output per 1M audio tokens (non-global) | A8 | 0.34 | 1.35 | 13.50 | [Model Garden](https://cloud.google.com/model-garden/pricing) |
| Azure AI content safety (built into the model deployment) | Model Armor | $0.10 per 1M tokens; first 2M free | Prompts and responses only: 2.25M tokens expected, 12M high | 0.00 | 0.03 | 1.00 | [Model Armor](https://cloud.google.com/security/products/model-armor) |
| Foundry evaluations, ASSERT, classic evals | Gen AI evaluation service (judge tokens) plus captured agent turns | Hydrogen token prices; $10.96 per run expected, $15.55 high | A17 | 10.96 | 43.86 | 186.66 | [Agent Platform pricing](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing) |
| Container Apps (voice web proxy, Agent 365 bridge), ASSERT job | Cloud Run services and jobs (voice proxy, MCP Toolbox, four write actions, ASSERT job) | $0.000024/vCPU-s, $0.0000025/GiB-s, $0.40/1M requests; instance-based $0.000018/vCPU-s, $0.000002/GiB-s; monthly free tiers | Expected inside free tiers. High: one always-on 1 vCPU / 2 GiB instance | 0.00 | 0.00 | 52.60 | [Cloud Run pricing](https://cloud.google.com/run/pricing) |
| Container Registry | Artifact Registry | ~$0.10/GiB-month; 0.5 GiB free | 3 images, about 3 GiB | 0.05 | 0.25 | 1.00 | [Artifact Registry pricing](https://cloud.google.com/artifact-registry/pricing) |
| VNet, private endpoint, private DNS | Private Service Connect, Cloud DNS, Cloud NAT | PSC $0.01/hour; DNS ~$0.20/zone-month; NAT $0.0014/VM-hour (cap $0.044/hour) + $0.045/GiB | A18 | 0.00 | 7.50 | 19.80 | [VPC pricing](https://cloud.google.com/vpc/network-pricing), [DNS](https://cloud.google.com/dns/pricing), [NAT](https://cloud.google.com/nat/pricing) |
| Application Insights, Key Vault | Cloud Trace, Logging, Monitoring, Secret Manager | 2.5M spans, 50 GiB logs and 6 secret versions free; then $0.20/1M spans, $0.50/GiB | Inside free tiers expected | 0.00 | 0.00 | 5.00 | [Observability](https://cloud.google.com/products/observability/pricing), [Secret Manager](https://cloud.google.com/secret-manager/pricing) |
| Entra sign-in for users and the voice web app | Workforce Identity Federation; the voice proxy keeps validating Entra tokens | $0 | — | 0.00 | 0.00 | 0.00 | [WIF](https://docs.cloud.google.com/iam/docs/configuring-workforce-identity-federation) |
| Agent user's Exchange mailbox and Teams presence | Google Workspace account for the agent (A14) | Business Starter $8.40 flexible ($7 annual); Business Standard $16.80 flexible | 1 account | 0.00 | 8.40 | 16.80 | [Workspace pricing](https://workspace.google.com/pricing.html) |
| Work IQ | Gemini Enterprise Microsoft 365 connectors (A15) | Included indexing storage; $5/GiB-month PAYG beyond it | Demo mailbox inside the allowance | 0.00 | 0.00 | 0.00 | [PAYG and quotas](https://docs.cloud.google.com/gemini/enterprise/docs/quotas-and-pay-as-you-go-usage) |
| Foundry toolbox (MCP) | ADK `MCPToolset`, MCP Toolbox for Databases on Cloud Run (priced above) | No separate charge | — | 0.00 | 0.00 | 0.00 | [Toolbox](https://docs.cloud.google.com/bigquery/docs/pre-built-tools-with-mcp-toolbox) |
| Bot Service F0, Teams channel | No equivalent; Gemini Enterprise is the channel | — | — | 0.00 | 0.00 | 0.00 | — |
| **Agent estate subtotal** | | | | **20.88** | **114.61** | **752.33** | |

What drives the agent estate: model tokens ($45.00) and evaluation runs ($43.86) in the expected
case, and Hydrogen tokens at HIGH thinking, always-on runtime and a warm Cloud Run instance in the
high case. Thinking is the main model-cost lever. The assumed output split is about 1,000 response
and tool-call tokens plus 1,000 thinking tokens per turn at LOW, and 1,200 plus 3,800 at the HIGH
default. Leaving Hydrogen on HIGH at expected volume would raise the servicing line from $45.00 to
about $78.75 (1,500 turns at 10k/5k). Agent
Search, which replaces an always-on Azure AI Search S1 service, stays inside its free tier at 95
documents.

## 4. Seats, reports and totals

| Line item | Unit price | Quantity | Low | Expected | High | Source |
| --- | --- | --- | ---: | ---: | ---: | --- |
| Gemini Enterprise seats | Enterprise from $30/seat-month; Team Standard from $20; Team Premium from $100; PAYG $0 seat fee plus usage | 5 seats (low: trial or PAYG; high: Team Premium) | 0.00 | 150.00 | 500.00 | [Gemini for business](https://cloud.google.com/gemini) |
| Data Studio (Option A report) | Free | 5 users | 0.00 | 0.00 | 0.00 | [Data Studio](https://cloud.google.com/data-studio) |
| Data Studio Pro (optional add-on, not in totals) | $9/user/project/month | 5 users, 1 project | — | (45.00) | (45.00) | [Data Studio](https://cloud.google.com/data-studio) |
| Looker (Option B), replaces Data Studio | No public price; annual contract; includes 10 Standard and 2 Developer users | A12 | 3,000.00 | 4,000.00 | 5,000.00 | [Looker pricing](https://cloud.google.com/looker/pricing) |

The report is basic: two pages, a few viewers, viewer's credentials for per-user row security.
Free Data Studio covers that, so Option A uses it in every case. Data Studio Pro adds team
workspaces, Google Cloud project ownership of assets and support; add $45 a month if those are
needed. The low case also has no seat charge (Gemini Enterprise trial or PAYG).

| Scenario | Low | Expected | High |
| --- | ---: | ---: | ---: |
| Data estate only (comparable to the Fabric and Databricks data estates) | $8.99 | $36.85 | $328.43 |
| Agent estate only (Foundry and Agent 365 equivalents), one month | $20.88 | $114.61 | $752.33 |
| Agent estate only, three months | $62.64 | $343.83 | $2,256.99 |
| **All-in, Option A (free Data Studio), one month** | **$29.88** | **$301.45** | **$1,580.76** |
| **All-in, Option A, three months (Jan–Mar 2027)** | **$89.63** | **$904.36** | **$4,742.28** |
| Option A with Data Studio Pro, one month | $74.88 | $346.45 | $1,625.76 |
| Option A with Data Studio Pro, three months | $224.63 | $1,039.36 | $4,877.28 |
| All-in, Option B (Looker), one month | $3,029.88 | $4,301.45 | $6,580.76 |
| All-in, Option B, three months | $9,089.63 | $12,904.36 | $19,742.28 |
| Option B as contracted (12-month Looker commitment) | $36,090 | $48,904 | $64,742 |

The last row is the Looker assumption x 12, plus three months of every other line. Looker is sold on annual contracts, so a three-month Looker trial is not something to
budget as three monthly payments.

**Budget ceiling to request: $5,000 for three months (Option A).** This is the high three-month
total ($4,742.28) rounded up. It also covers the high case with Data Studio Pro ($4,877.28). A
budget alert at 50%, 90% and 100% of $5,000 on the billing account would flag any overrun. Option B
(Looker) is not covered by this ceiling.

Expected all-in breakdown: seats $150 (50%), agent estate $114.61 (38%), data estate $36.85
(12%). BigQuery itself stays inside its free tier at this data size.

## 5. Free tiers and promotions

| Item | Terms | Ends | Effect on the estimate |
| --- | --- | --- | --- |
| Data Cloud agents (data agent, Data Engineering Agent, Data Science Agent) | Free trial | **2026-12-31** | Billed from January; included in all three months |
| Gemini 4 Hydrogen | No promotion; standard $1.50/$7.50 per 1M (global) | — | Used as listed. Gemini 3.8 Flash's introductory $0.75/$3.75 ends 2026-12-31 and isn't used |
| Agent Registry skill scanning | Free, then $8 per 1M input tokens | **2026-12-31** | Not used |
| Looker Conversational Analytics | Promotional access; pooled allocations then $3/$20 per 1M tokens overage | **2027-01-31** | Only affects Option B; overage not modeled |
| Google Cloud Free Trial | $300 credit for 90 days, new customers | 90 days from sign-up | Not applied. It would cover most of the Option A expected spend for one month if a new account were used |
| Gemini Team Standard / Gemini Enterprise trials | 30 days | 30 days | Used only in the low case |
| Google Workspace trial | 14 days | 14 days | Not applied |
| BigQuery free tier | 10 GiB storage and 1 TiB queries per billing account per month | Ongoing | Covers storage and queries in low and expected |
| Knowledge Catalog | 100 DCU-hours standard processing; 1 MiB metadata | Ongoing | Premium scans are not covered |
| Agent Search | 10,000 queries and 10 GiB index a month | Ongoing | Covers document retrieval in low and expected |
| Model Armor | 2M tokens a month | Ongoing | Covers the low case |
| Weather API, Search grounding | 10,000 and 5,000 calls a month | Ongoing | Covers Web IQ in all cases |
| Cloud Run, Logging, Trace, Scheduler, Artifact Registry, Secret Manager | Monthly free allowances (see tables) | Ongoing | Keep those lines at $0 or near it expected |
| TimesFM 3.0 in `AI.FORECAST` | $0.05/$0.20 per 1M tokens; Google lists 2026-12-14 as the target enforcement date | Preview | Not used; TimesFM 2.5 is the default |

## 6. Context: Fabric, Foundry and Databricks

These are for orientation only. Azure figures are list prices from the
[Azure Retail Prices API](https://prices.azure.com/api/retail/prices) for East US 2, read
2026-12-15, at the same usage assumptions. The Databricks line is the sibling branch's estimate and
is still pending live billing data.

| Platform | Cost basis | Month | Three months |
| --- | --- | ---: | ---: |
| Fabric data estate | F2 capacity, $0.18/CU-hour x 2 CU x 730 h, pay-as-you-go, always on. Pausing nightly lowers it. Power BI viewers on F2 need Pro licenses (not included) | $262.80 | $788.40 |
| Foundry agent estate, metered lines only | AI Search Standard S1 $0.336/hour always on ($245.28); `gpt-5.4-mini` $0.75/$4.50 per 1M global at A6 ($18.00); Agent 365 bridge Container App idle at 1 vCPU / 2 GiB ($23.65); Container Registry Basic ($5.07). Excludes semantic ranker queries, Voice Live, evaluations, private endpoint and all licenses (Agent 365, Microsoft 365, Copilot) | ~$292 | ~$876 |
| Azure Databricks data estate | 2X-Small serverless SQL warehouse with 5-minute auto-stop, serverless jobs, storage. **Pending:** replace with actual DBU and storage usage from the migration branch | ~$35–70 | ~$105–210 |
| Google Cloud data estate | Section 2, expected (range $8.99–$328.43) | $36.85 | $110.55 |
| Google Cloud agent estate | Section 3, expected, Gemini 4 Hydrogen (range $20.88–$752.33) | $114.61 | $343.83 |

The biggest structural difference in the agent estate is retrieval. Azure AI Search S1 bills about
$245 a month whether or not it is queried, while Agent Search is free up to 10,000 queries a month.
On the Google side, seats (Gemini Enterprise, plus a Workspace account for the agent) cost more
than any metered agent line.

The estates are not fully like-for-like:

- Fabric's F2 is a fixed capacity, and Fabric's Data Agent and Copilot usage draw from it.
- Google bills data-agent tokens and Gemini Enterprise seats separately.
- Databricks bills SQL warehouse DBUs. Genie usage by people is free until 2027-01-31.

## 7. Not included

- Engineering time to rewrite 21 DAX measures, the report, the four write actions, the data
  agent context, and to port the hosted agent from Agent Framework to ADK.
- Paid Google Cloud support, committed-use discounts, Flexible Savings Plans.
- Looker Conversational Analytics overage after 2027-01-31.
- Microsoft 365 licenses that remain if Work IQ still reads a Microsoft 365 tenant, and any
  Microsoft-side costs if parts of the Foundry stack are kept.
- An Agent Identity charge (not published) and a Gemini Enterprise seat for the agent itself
  (not verified whether one is needed).
- RAG Engine as the retrieval option. Its managed database runs on Spanner and bills all month,
  which is why Agent Search is used instead.
- A cascaded voice design (Chirp speech-to-text at $0.016/minute and Chirp 3 HD text-to-speech at
  $30 per 1M characters) instead of the Live API.
- Model alternatives, expected case for the servicing agent only (A6 token mix): Gemini 4 Neon,
  the next tier up, $3/$15 per 1M: $90.00 instead of $45.00. Gemini 3.5 Flash-Lite, an older
  economy model, $0.30/$2.50: $12.00. Using the `us` multi-region endpoint for data residency
  instead of global adds 10% ($49.50).
- Voice. Gemini 4 Hydrogen does not support the Live API, so the voice line stays on Gemini 3.8
  Live.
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
[Gemini FAQ](https://cloud.google.com/gemini/faq),
[Gemini Enterprise editions](https://docs.cloud.google.com/gemini/enterprise/docs/editions),
[Gemini Enterprise PAYG and quotas](https://docs.cloud.google.com/gemini/enterprise/docs/quotas-and-pay-as-you-go-usage),
[Agent Platform](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing),
[Agent identity](https://docs.cloud.google.com/gemini/platform/scale/runtime/agent-identity),
[Agent Registry](https://docs.cloud.google.com/agent-registry/pricing),
[Model Garden](https://cloud.google.com/model-garden/pricing),
[partner models](https://cloud.google.com/model-garden/partner-models/pricing),
[Agent Search](https://cloud.google.com/generative-ai-app-builder/pricing),
[RAG Engine billing](https://docs.cloud.google.com/gemini/platform/build/rag-engine/rag-engine-billing),
[Model Armor](https://cloud.google.com/security/products/model-armor),
[Text-to-Speech](https://cloud.google.com/text-to-speech/pricing),
[Speech-to-Text](https://cloud.google.com/speech-to-text/pricing),
[Maps Platform](https://developers.google.com/maps/billing-and-pricing/pricing),
[Google Workspace](https://workspace.google.com/pricing.html),
[Cloud Run](https://cloud.google.com/run/pricing),
[Artifact Registry](https://cloud.google.com/artifact-registry/pricing),
[VPC and Private Service Connect](https://cloud.google.com/vpc/network-pricing),
[Cloud DNS](https://cloud.google.com/dns/pricing),
[Cloud NAT](https://cloud.google.com/nat/pricing),
[Observability](https://cloud.google.com/products/observability/pricing),
[Secret Manager](https://cloud.google.com/secret-manager/pricing),
[Workforce Identity Federation](https://docs.cloud.google.com/iam/docs/configuring-workforce-identity-federation),
[Storage Transfer Service](https://cloud.google.com/storage-transfer/pricing),
[Free tier and trial](https://cloud.google.com/free/docs/free-cloud-features),
[Cloud Billing Catalog API](https://cloud.google.com/billing/v1/how-tos/catalog-api),
[Azure Retail Prices API](https://prices.azure.com/api/retail/prices).
