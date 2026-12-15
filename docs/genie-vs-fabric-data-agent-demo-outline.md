# Demo outline: Fabric Data Agent and Databricks Genie, side by side

A rough run of show, about 25–30 minutes. It uses the same hotel data and the same questions on both
sides. The feature details are in [genie-vs-fabric-data-agent-comparison.md](genie-vs-fabric-data-agent-comparison.md).

Both sides are live. The Genie answers below were observed through the
Conversation API on 2026-12-15. See the [Databricks runbook](../databricks/README.md).

## Before the demo

- [ ] Resume the Fabric capacity. Subscription governance automation pauses it overnight:
  `az fabric capacity resume --resource-group rg-mcasalainas-4iqs-zmansoor --capacity-name hotelcapacity`
- [ ] Start the Databricks serverless SQL warehouse so the first Genie answer doesn't wait on a cold start.
- [ ] Sign in to Fabric (`Hotel` workspace) and to the Databricks workspace in two browser windows placed side by side.
- [ ] Open, on the left: Fabric `HotelOperationsAgent`, `HotelOperationsReport`, `HotelOperationsOntology`.
- [ ] Open, on the right: the Genie Agent, the AI/BI dashboard, and Catalog Explorer on the `hotel_databricks_eastus2` catalog.
- [ ] Run every demo question once on both sides and confirm the expected answers below.
- [ ] Keep the latest validation output (isolation checks and benchmarks) ready as a backup.

## 1. Same data, two platforms (3 min)

- Fabric: the two lakehouses, `HotelOperationsModel`, and the report's two pages.
- Databricks: the `hotel_databricks_eastus2` catalog with two schemas, the metric views, and the two dashboard pages.
- Show that the headline KPIs match: Completed Stay Count **117,539**, OCC **73.26%**, Room Revenue **2,787,383,441.99**. Room Revenue is a raw sum of `room_revenue` across the 8 property currencies (USD, EUR, BRL and others), so don't present it as dollars.

## 2. Where the context lives (8 min)

Walk through the configuration on both sides, one row at a time.

| Show this in Fabric | Then this in Genie | Point to make |
| --- | --- | --- |
| Data agent instructions (routing, temporal boundary, acronyms) | General instructions | Same agent-wide rules |
| Data source instructions on `HotelGuestServices` | Table descriptions, join relationships, SQL expression instructions | Genie has no per-source field. The guidance is split across several objects. |
| Example queries on a lakehouse source | Example SQL queries, one parameterized, with usage guidance | Both have examples. Genie can label a parameterized one as a verified answer. |
| Topics (`fabric/data-agent/topics/`) | Pages in Genie Ontology | Closest match, not identical |
| Semantic model measures | Metric views, Genie measures | Governed KPIs on both sides |
| Ontology: 10 entities, 8 relationships | Primary and foreign keys and Genie join relationships | Typed graph model vs. key-based relationships |
| — | Entity matching on a status or city column | Genie-only feature |

## 3. Same questions, side by side (10 min)

Ask each question in a fresh conversation on both sides, then open the generated query or run steps.

| # | Question | Expected answer | Shows |
| --- | --- | --- | --- |
| 1 | What is the official property name for the hotel identified as HTL-004? | Hotel Scottsdale Sonoran Resort | Basic lookup |
| 2 | What disputed minibar charge is recorded for folio FOL-0000001? | 15.00, minibar | Guest-services routing |
| 3 | Using HotelOperationsModel, what is the chainwide Completed Stay Count? | 117,539 | DAX on Fabric vs. metric view on Genie |
| 4 | Using the November 8, 2026 temporal boundary, identify Maria Garcia's nearest upcoming reservation. Include its reservation identifier, official property name, internal property identifier, check-in date, check-out date, and status. | RES-FAMILY-2026, Hotel Scottsdale Sonoran Resort, HTL-004, 2026-11-17 to 2026-11-19, future | Instructions applied consistently |
| 5 | For reservation RES-FAMILY-2026, trace the guest who booked it, any resulting stay, maintenance requests triggered by that stay, and their work orders. | Guest GST-000001 (Maria Garcia). No stay record, so no linked maintenance requests or work orders. | Key joins stop at the missing stay. For a positive control, the raw `RES-INSTAY` fixture reaches `STY-0000002`, `MR-HVAC`, and `WO-HVAC`. |
| 6 | What is ADR? | Average Daily Rate | Glossary |

For each answer, show:

- Fabric: run steps (chosen source and generated T-SQL or DAX), or the result CSV and deep link when called over MCP.
- Genie: the generated SQL, and in Agent mode the citations.

## 4. Things only one side does (4 min)

- Fabric: one agent mixing T-SQL and DAX; the ontology and Graph model items; the published MCP endpoint
  already used by the hotel servicing agent through the Foundry toolbox.
- Genie: entity matching on a misspelled city name; a verified answer from a parameterized example;
  benchmarks and the Monitor tab; Genie One drawing on Genie Ontology.

Only show a difference that was verified during validation. Do not show ontology graph traversal on
either side: in this tenant the Fabric graph is not queryable and the ontology is not mounted in the agent.
Don't present a single Fabric miss as a capability gap. In repeated runs the Fabric agent sometimes
omitted the reservation ID or WO-HVAC and passed on other runs. Run a question twice if it misses.

## 5. Quality and operations (3 min)

- Fabric: the 7 isolation checks run over MCP, and the `evaluate_data_agent` SDK.
- Genie: the same checks as benchmarks, with LLM-judge scores.
- Close on cost and operations: the Fabric F2 capacity vs. serverless SQL with auto-stop, plus the Genie
  pricing promotion that runs through 2027-01-31.

## Fallbacks

- **Fabric capacity paused or unavailable:** resume it, then wait about a minute. If it still won't
  respond, show the saved MCP isolation-check output from 2026-12-14 (all 8 questions passed).
- **Genie warehouse slow to start:** ask a simple warm-up question first, or show the saved benchmark run.
- **Databricks workspace unavailable:** show the drafted Genie configuration and the source-data
  checks. Do not present an offline answer as a Genie response.
- **A preview feature is missing** (Fabric query templates or Ontology source; Genie subagents or Pages):
  say so, skip that row, and show the configuration file in the repo instead.
- **An answer differs between the two sides:** run the source SQL directly to show which is right, and
  note it as a finding.
