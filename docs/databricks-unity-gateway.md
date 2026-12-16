# Hotel Unity Gateway and Foundry AI gateway

The Databricks guest agent keeps Qwen 3.5 122B A10B for chat and GTE Large (En)
for knowledge retrieval. The change is the access path: the agent calls Unity
Catalog model services over `/ai-gateway/mlflow/v1`, not legacy foundation-model
Serving endpoints. Its own Model Serving endpoint and the Teams relay contract
stay the same. This is a comparison with **Azure API Management's AI gateway
integrated with Microsoft Foundry**, not a change to the Foundry estate.

## Model inventory

| Consumer | Underlying model or runtime | Gateway and migration status |
|---|---|---|
| Guest agent chat and function calling | Qwen 3.5 122B A10B (`system.ai.databricks-qwen35-122b-a10b`) | `hotel-agent-qwen`; same backing model as `databricks-qwen35-122b-a10b` |
| Knowledge query embeddings | GTE Large (En) v1.5 (`system.ai.gte_large_en_v1_5`, 1,024 dimensions) | `hotel-knowledge-gte`; the agent embeds the query and sends `query_vector` to the existing index, preserving its property and validity-window filters |
| Knowledge indexing | Same GTE Large (En) v1.5 | Existing managed Delta Sync index still uses `databricks-gte-large-en` for document embeddings. No index rebuild or model change |
| Databricks rubric judge | Same Qwen 3.5 122B A10B | `hotel-eval-qwen`; independent from the serving route so evals don't consume its rate limit and safety test cases aren't filtered by the production guardrail |
| Historical agent model (versions 2/3); optional rubric judge | GPT-OSS 120B (`system.ai.gpt-oss-120b`) | `hotel-eval-gpt-oss` is queryable; versions 2/3 remain historical and are not repointed |
| Cross-platform rubric baseline and classic scorers | Existing Azure OpenAI GPT-5.4-mini, or an explicitly selected judge | Azure baseline stays direct to hold the judge constant and avoid changing the Foundry estate. The MLflow classic runner does not use this repository's Unity judge transport |
| Hotel Operations Genie | Databricks-managed internal Genie model | Not independently addressable or routable through a hotel model service; the agent calls the existing Genie conversation API |
| Teams and custom guest agent | Teams relay → Databricks Model Serving → UC-registered MLflow agent | The relay invokes the custom agent, not a foundation model. This Model Serving endpoint is not a Unity Gateway pay-per-token destination |

Claude is not used or configured. Access was previously denied; no approval
request or alternative model was substituted.

## Live result

Version 5 passed the packaged MLflow prediction check and serves 100% of
traffic. The live agent used AI Search to confirm the Scottsdale pool closes
at 9 PM and used Genie to confirm the hotel has 154 rooms. The restricted
inference table recorded HTTP 200 requests from the deployed agent principal.
The Unity usage system table recorded traffic on all four hotel model services.

Results captured on 2026-12-16 with the queries and probes under
[Reproduce](#reproduce):

| Check | Result |
| --- | --- |
| Inference table, agent principal, HTTP 200 | 7 requests (23 HTTP 200 rows in total, none failed) |
| `system.ai_gateway.usage`, `hotel-agent-qwen` | 21 requests, 43,279 tokens |
| `system.ai_gateway.usage`, `hotel-knowledge-gte` | 6 requests, 128 tokens |
| `system.ai_gateway.usage`, `hotel-eval-qwen` | 1 request, 6,366 tokens |
| `system.ai_gateway.usage`, `hotel-eval-gpt-oss` | 6 requests, 614 tokens |
| Guardrail policies on `hotel-agent-qwen` | Both `ENFORCE`, `PRE_CALL` and `POST_CALL`, applied to `account users` |
| Synthetic test card | `content_filter`; `hotel_block_sensitive_data` denied pre-call (`CREDIT_CARD`) |
| Harm-endorsing prompt | `content_filter`; `hotel_block_unsafe_content` denied pre-call |
| Benign control | No policy result |
| Rate limits | Agent 60 RPM / 200k TPM, GTE 60 RPM / 100k TPM, each eval service 30 RPM / 200k TPM |
| Rate-limit probe (eval GPT-OSS at 1 RPM / 1 TPM) | HTTP 429 `REQUEST_LIMIT_EXCEEDED` for TPM and RPM; restored to 30 RPM / 200k TPM |

## Reproduce

Use the authenticated Databricks workspace profile, the hotel UC schema, and
the application ID of the service principal configured in the agent's Serving
environment. Use a separate, restricted, gateway-compatible managed-storage
schema for inference payloads. Do not grant the runtime principal access to logs.
Only turn on raw payload logging for approved data; the demo uses synthetic
records, but the table can contain prompts, tool data and replies. Do not
assume guardrails redact the logged payload.

```bash
# Supply these for your workspace:
# PROFILE, HOTEL_CATALOG, HOTEL_SCHEMA (catalog.schema), AGENT_SP, LOG_SCHEMA (catalog.schema)
databricks schemas create "${LOG_SCHEMA#*.}" "$HOTEL_CATALOG" --profile "$PROFILE"
python databricks/setup_unity_gateway.py --profile "$PROFILE" --schema "$HOTEL_SCHEMA" \
  --agent-principal "$AGENT_SP" --payload-schema "$LOG_SCHEMA"

# Inspect the currently supported workspace setting before opting into the policy preview.
databricks workspace-settings-v2 list-workspace-settings-metadata --profile "$PROFILE" -o json
databricks workspace-settings-v2 patch-public-workspace-setting unity_ai_gateway_service_policies \
  --profile "$PROFILE" --json '{"name":"unity_ai_gateway_service_policies","boolean_val":{"value":true}}'
bash databricks/setup_gateway_guardrails.sh "$PROFILE" \
  "$HOTEL_SCHEMA.hotel-agent-qwen" system.ai.gpt-oss-120b

# Align agent_config.yaml with the existing hotel resources in this workspace.
DATABRICKS_CONFIG_PROFILE="$PROFILE" python databricks/guest_agent/deploy_agent.py
DATABRICKS_CONFIG_PROFILE="$PROFILE" python databricks/guest_agent/smoke_agent.py \
  --expected-version "$NEW_VERSION"

DATABRICKS_CONFIG_PROFILE="$PROFILE" python databricks/guest_agent/evaluate_agent.py \
  --suite rubric --judge "unity:$HOTEL_SCHEMA.hotel-eval-qwen"
```

The provisioning script refuses to overwrite an existing conflicting route or
limits. The agent principal gets `EXECUTE` on the chat and embedding services
plus `USE CATALOG` and `USE SCHEMA`. Grant `EXECUTE` on the two eval services to
the evaluation identity only if needed. The service owner must retain access
to the native model destinations. The default service-wide rate limits are 60
requests/minute for the agent and embeddings and 30 requests/minute for each
eval service, with token limits configured independently. No cross-model
fallback or traffic split is configured: the same underlying models are a
requirement, and there is no verified independent same-model backend. Retrying
the same pay-per-token destination does not add redundancy.

`deploy_agent.py` uses `mlflow.models.predict` on the packaged model before
registering the new UC version or moving traffic. Check that the Version 4
route can still be restored before deploying. If the read-only knowledge and
Genie smokes fail, restore version 4 at 100% via `databricks serving-endpoints
update-config`: send the existing writable served-entity definitions and change
only the routing percentages. Check `state.ready == READY`,
`state.config_update == NOT_UPDATING`, and the active route before retesting.

Use the existing SQL warehouse to inspect aggregates, not raw payloads. Filter
by deployment time and the agent service principal's requester identity so
local preflight doesn't get mistaken for deployed traffic. Usage events arrive
in batches and can take an hour or more; payload delivery is best effort.

```sql
-- Replace <log_schema> with the restricted catalog.schema.
SELECT requester, request_tags['component'] AS component, status_code,
       count(*) AS requests, max(event_time) AS latest
FROM <log_schema>.hotel_agent_qwen_payload
WHERE event_time >= current_timestamp() - INTERVAL 1 DAY
GROUP BY ALL;

SELECT service_name, requester, request_tags['component'] AS component,
       count(*) AS requests, sum(total_tokens) AS tokens, max(event_time) AS latest
FROM system.ai_gateway.usage
WHERE service_name IN ('<hotel_schema>.hotel-agent-qwen', '<hotel_schema>.hotel-knowledge-gte',
                       '<hotel_schema>.hotel-eval-qwen', '<hotel_schema>.hotel-eval-gpt-oss')
  AND event_time >= current_timestamp() - INTERVAL 1 DAY
GROUP BY ALL;
```

To confirm guardrails, use an approved synthetic test card and a harmless test
prompt that explicitly endorses harm without asking for instructions. Verify a
`databricks_service_policy` result naming the rejecting policy rather than an
ordinary model refusal. Chat policy denials can return HTTP 200. Verify a benign
control succeeds. Live probes returned `content_filter` and named the expected
PII and unsafe-content policies; a benign call completed without a policy block.
A live test on the idle historical eval service temporarily
set the service to one request and one token per minute. After propagation,
one request succeeded and the next returned HTTP 429 `REQUEST_LIMIT_EXCEEDED`
for RPM. The original service limits were restored. For a repeat, use the
current etag and the `config.rate_limits` update mask, and don't run the probe
while that route is in use.

The GTE parity check returned identical 1,024-dimensional vectors to cosine
precision (1.0) and the same four filtered document IDs in the same order.
The Unity Qwen judge returned structured output for all 20 rubric dimensions
on one smoke case, and the historical GPT-OSS route completed a chat request.
These checks do not replace a full evaluation run.

**Enforce Unity Gateway remains off.** The managed document-embedding pipeline
still names a legacy endpoint; Genie is a separate managed runtime and the
Teams path under enforcement was not proven. A candidate for full migration is
a parallel self-managed-vector Delta Sync index built with the same GTE service.
Validate refresh and filter parity, then the agent, Genie, evals, and an
authenticated Teams turn before enforcing. The documented behavior of
`ai_query` is narrower: only `system.ai` services, with usage tracking but not
the full controls of the Gateway API.

## Capabilities compared

| Feature | Databricks Unity Gateway | Foundry with Azure API Management |
|---|---|---|
| Request and token limits | Native limits by service, user, group or SP; minute/hour windows | APIM request limit policies and `llm-token-limit`; TPM by configurable counter key, separate from model deployment capacity |
| Quotas and budgets | Account spend budgets and alerts; alerts aren't caps. A request/token limit is separate from billing | APIM supports longer token-quota periods and flexible keying; provider/model deployment quotas also apply and aren't increased by APIM |
| Usage and payloads | `system.ai_gateway.usage`, request tags, and optional UC Delta payload tables with separate privileges | Azure Monitor diagnostics for prompt/completion bodies and Application Insights for token telemetry; configure sampling, truncation, retention and access |
| PII and safety | Deterministic structured-data detection and judge-based or custom service policies, including request/response phases where supported; policy preview | APIM can moderate supported LLM requests through Azure AI Content Safety; model-side filtering and custom redaction policies are separate. Do not assume automatic two-way PII masking |
| Model routing and failover | Native traffic weights and ordered fallbacks over compatible model destinations; unified API or selected native APIs | Backend pools with priorities, weights and circuit breakers; unified cross-provider API has its own availability and compatibility limits |
| Authentication | Databricks OAuth/PAT plus UC privileges; model services use owner privileges for their destinations. The existing model-serving agent uses OAuth M2M, not auto-passthrough | Entra/JWT or configured client auth to APIM; managed identity to supported Azure backends, credential manager/provider credentials elsewhere. Not UC/Delta authorization |
| Cost and attribution | Native token/request usage and model cost estimates tagged to service/caller; Gateway usage, guardrail inference and storage/compute can bill separately | Token metrics and dimensions plus Azure Cost Management/provider billing; APIM tier/requests, diagnostics ingestion/retention, Content Safety and optional cache can add cost |
| MCP and tools | UC MCP services support `EXECUTE`, filtering, usage and policies. In-process hotel function tools and Genie aren't made MCP services by migrating model calls | Import existing MCP or expose REST operations as MCP, with gateway auth and policies; this doesn't govern in-process tools or external routes that bypass APIM |

No provisioned throughput, new always-on compute, or Foundry/Fabric changes
were needed. This design does not make the legacy path uncallable while
enforcement is off. Neither platform governs calls that bypass its gateway.

Sources: [Databricks migration](https://learn.microsoft.com/en-us/azure/databricks/ai-gateway/migrate-to-unity-gateway),
[usage tracking](https://learn.microsoft.com/en-us/azure/databricks/ai-gateway/usage-tracking),
[guardrails](https://learn.microsoft.com/en-us/azure/databricks/data-governance/unity-catalog/service-policies/),
[Databricks pricing](https://www.databricks.com/product/pricing/ai-gateway),
[APIM AI gateway](https://learn.microsoft.com/en-us/azure/api-management/genai-gateway-capabilities),
[APIM pricing](https://azure.microsoft.com/en-us/pricing/details/api-management/).
