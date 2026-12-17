# Hotel guest-services agent (ADK on Agent Engine)

The Google Cloud port of the Foundry v5 demo agent (`src/hotel-servicing-agent/`) and the
Databricks guest agent. It is an ADK 2.16 agent (`hotel_guest_agent.agent:root_agent` /
`app`) for Agent Engine (Vertex AI Agent Engine) in `us-east4`.

Status: built and tested offline only. The project has no billing yet, so the agent has not
been deployed and no live Gemini, Agent Search, Conversational Analytics or Model Armor
call has been made.

## Model

- Default model: `gemini-4-hydrogen`. Override it with `HOTEL_MODEL_ID` or the `model` field
  in `gcp/config.json`.
- Gemini 4 Hydrogen is served only from the `global`, `us` and `eu` locations, not from
  `us-east4`, so `HOTEL_MODEL_LOCATION` defaults to `global`. The Agent Engine runtime still
  runs in `us-east4`.
- Sources:
  - https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-hydrogen
  - https://aistudio.google.com/docs/models/gemini-4-hydrogen
- The model is built as `google.adk.models.Gemini(model=..., client_kwargs={"enterprise": True,
  "project": ..., "location": ...})`. This signature was checked against the installed ADK
  2.16.0 source.
- No live call has been made, so it is not yet confirmed that this project has access to
  the model.

## Tools

| Mode | Tools |
|---|---|
| Read-only (default, `HOTEL_READ_ONLY_DEMO=true`) | `search_hotel_knowledge`, `query_hotel_operations_data` |
| Writes (`HOTEL_READ_ONLY_DEMO=false` and `HOTEL_ENABLE_WRITES=true` and `HOTEL_ACTIONS_URL`) | the two above, plus `prepare_reservation_action`, `prepare_restaurant_action`, `prepare_billing_dispute_action`, `prepare_service_request_action`, `confirm_hotel_action` (7 total) |

What each tool does:
- `search_hotel_knowledge`: Agent Search (Discovery Engine) through
  `gcp/knowledge/hotel_knowledge/search.py`.
  - The tool itself always sends the validity-window filter
    (`valid_from_key <= D AND valid_to_key >= D`). When a hotel is known, it also sends
    `property_id: ANY("HTL-x", "chain-wide")`.
  - It drops any result outside that scope.
  - It returns citations.
- `query_hotel_operations_data`: calls the Conversational Analytics data agent through the
  `gcp.data_agent.chat` chat endpoint.
- Write tools: these use a prepare/confirm pair.
  - Prepare stores a pending action in session state.
  - Confirm must come from the same user in a later invocation. Confirm then requests a
    confirmation token from the actions service and commits with a stable idempotency key.

## Privacy and authorization guards (`guards.py`)

- **Named-guest lookups are refused before any backend call.** A `before_tool_callback`
  returns the refusal, so ADK skips the tool.
  - In read-only mode, these lookups are always refused.
  - In write mode, they need the `hotel.staff` scope or a guest ID listed in
    `hotel_authorized_guest_ids`.
- **Write tools are blocked unless all of these hold:**
  - The session's `tenant_id` equals `HOTEL_EXPECTED_TENANT_ID`.
  - The user has the `hotel.<action_type>.write` scope.
  - Writes are enabled.
- **Model Armor (optional).** Set `HOTEL_MODEL_ARMOR_ENABLED=true` and
  `HOTEL_MODEL_ARMOR_TEMPLATE=...`.
  - A `before_model_callback` calls `templates/T:sanitizeUserPrompt` and blocks on
    `MATCH_FOUND`.
  - It fails closed unless configured otherwise.
  - Docs: https://docs.cloud.google.com/model-armor/sanitize-prompts-responses

### Session state contract (set by the Teams relay)

| Key | Meaning |
|---|---|
| `user_upn`, `user_oid` | Federated end-user identity |
| `tenant_id` | Entra tenant of the user |
| `hotel_scopes` | List such as `["hotel.staff", "hotel.reservation.write"]` |
| `hotel_authorized_guest_ids` | Guest IDs the user may act for |
| `hotel_pending_actions` | Internal; written by the prepare tools |

Security note: the agent trusts session state. Anyone with direct Agent Engine access could
create a session with forged scopes. The actions service also trusts the `x-hotel-*` identity
headers from the allowlisted agent service account. Before you enable writes, have the
relay pass signed claims and verify them in the agent and in the actions service.

## Configuration

Settings are read from environment variables, then a bundled `runtime_config.json` (written by
`deploy.py`), then `gcp/config.json`. Agent Engine reserves `GOOGLE_CLOUD_PROJECT` and the
`GOOGLE_CLOUD_AGENT_ENGINE*` / `X_GOOGLE_*` prefixes, so the agent uses `HOTEL_*` variables:

`HOTEL_PROJECT_ID`, `HOTEL_REGION`, `HOTEL_BUSINESS_DATE`, `HOTEL_MODEL_ID`,
`HOTEL_MODEL_LOCATION`, `HOTEL_READ_ONLY_DEMO`, `HOTEL_ENABLE_WRITES`,
`HOTEL_EXPECTED_TENANT_ID`, `HOTEL_ACTIONS_URL`, `HOTEL_ACTIONS_AUDIENCE`,
`HOTEL_KNOWLEDGE_LOCATION`, `HOTEL_KNOWLEDGE_ENGINE_ID`, `HOTEL_KNOWLEDGE_SERVING_CONFIG`,
`HOTEL_MODEL_ARMOR_ENABLED`, `HOTEL_MODEL_ARMOR_TEMPLATE`, `HOTEL_MODEL_ARMOR_LOCATION`,
`HOTEL_CONFIG_PATH`.

## Run and deploy

```bash
# Offline checks
gcp/.venv/bin/python -m pytest tests/unit/test_gcp_agent.py -q
gcp/.venv/bin/python gcp/agent/deploy.py --dry-run      # stages build/stage and prints the config

# Local run (calls Gemini, so it needs billing and ADC)
gcp/.venv/bin/python gcp/agent/run_local.py "What time is checkout at Hotel Seattle Waterfront?" \
  --state '{"user_upn":"demo@contoso.com","tenant_id":"TENANT"}'

# Deploy after billing (read-only)
gcp/.venv/bin/python gcp/agent/deploy.py --staging-bucket gs://BUCKET \
  --service-account AGENT_SA_EMAIL
# Update an existing engine instead of creating one
gcp/.venv/bin/python gcp/agent/deploy.py --staging-bucket gs://BUCKET --agent-engine-id ENGINE_ID
```

`deploy.py` uses `vertexai.Client(...).agent_engines.create/update` with
`AdkApp(app=app, enable_tracing=True)`. These calls were checked against
google-cloud-aiplatform 2.12.0. The packages `hotel_guest_agent`, `hotel_knowledge` and
`gcp/data_agent` are staged as `extra_packages`. Writes stay off unless you pass
`--enable-writes --actions-url URL`.

The runtime service account needs to call Gemini, Discovery Engine search, the Conversational
Analytics API, and BigQuery (through the data agent). Choose the exact role names with your
IAM admin. They were not verified here, and this repo does not change IAM.

## Eval interface

`hotel_guest_agent.eval_api.ask(prompt, session_id, state=None) -> {text, tool_calls, citations}`
runs the agent in-process with ADK's `InMemoryRunner` for the eval harness.
