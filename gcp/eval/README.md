# GCP evaluation harness

This folder has two evaluation parts:

1. **Data-agent benchmarks** (`benchmarks.py`): 9 questions asked of the Conversational Analytics data agent (`gcp/data_agent`). Each is scored with the Genie matcher and checked against reference SQL executed in BigQuery.
2. **Agent suites**, both run against the GCP ADK agent on Vertex AI Agent Engine:
   - `rubric.py`: the 10-case, 20-dimension hotel-servicing rubric.
   - `standard.py`: the 20-case, 13-metric standard ("classic") suite.

Both suites use a pluggable judge (`judges.py`).

Results are written to `results/<suite>-<timestamp>/` (gitignored) as `results.jsonl` and `summary.md`, plus cached `responses/` and `judgments/` so reruns can regrade without calling the agent again.

## The 9 data-agent benchmarks

- **7 checks from Fabric `fabric/data-agent/draft/quality-gates.json`.** Its 7 `isolationChecks` carry the same names, questions and expected terms as its `businessFixtures` and as the 7 Genie benchmarks in `databricks/build_genie.py`. They count once.
- **2 record traversals from `databricks/verify_genie.py` `TRAVERSALS`:**
  - `family-reservation-no-stay`, with verify_genie's extra rule that the answer must say there is no linked stay and must not substitute STY/MR-HVAC/WO-HVAC records.
  - `in-stay-maintenance`.

That totals 9: the full set both platforms check. Fabric's other quality gates, `requiredAcronyms` (20) and `minimumExampleQueriesPerSource` (10), are structural. The glossary covers all 20 required acronyms, and the offline tests assert this. Examples aren't scoped per source in Conversational Analytics; all 42 are in one list.

A benchmark passes when all three of these hold, matching `verify_genie`:
- The agent actually executed a query.
- Every expected term appears, case-insensitive with thousands separators ignored.
- The extra rule, where one applies, is satisfied.

`referenceMatch` is reported alongside as extra information. It's the fraction of reference-result values that appear in the answer.

### Reference SQL results

The reference SQL is in `REFERENCE_SQL`. It's GoogleSQL ported from Genie's `BENCHMARK_SQL`; questions that name more columns than the Genie SQL returned have those columns added.

- **Dry run:** 9/9 valid.
- **Execution:** 9/9 succeeded. Expected rows are stored in `expected/benchmarks.json`.
- **Expected terms:** every expected term appears in its reference result (`termsMissingFromReference` is empty for all 9). For example, `semantic-model-completed-stays` returns `117539` from `hotel_semantic.hotel_property_kpis`, which matches Fabric and Genie's `117,539`.

## Agent suites

### Client interface

`agent_client.AgentEngineClient.ask(prompt, session_id=None)` returns `{text, tool_calls:[{id,name,args,output}], citations, events, session_id}`. It makes two calls:

- **Create a session:** `POST https://{loc}-aiplatform.googleapis.com/v1/{reasoningEngine}:query` with `{"class_method": "async_create_session", "input": {"user_id"}}`.
- **Ask:** `POST …:streamQuery?alt=sse` with `{"class_method": "async_stream_query", "input": {user_id, session_id, message}}`.

Both shapes come from the [Agent Engine ADK usage page](https://docs.cloud.google.com/agent-builder/agent-engine/use/adk), accessed 2026-12-16.

How the streamed response is turned into a result:
- Partial events are skipped.
- The final text is the last model event that carried text.
- Function calls are paired with their responses by id, or by name when there's no id.

`as_judged_output` renders the result as the Responses-style item list the Foundry and Databricks judges graded, so the prompts stay identical.

The engine is resolved in this order:
1. `--engine`, either an ID or a full resource name.
2. The environment variable `GCP_AGENT_ENGINE`.
3. `gcp/config.json` `agent_engine_id`, `agent.resource_name` or `agent.engine_id`.

### Judges

| Spec | Implementation | Notes |
|---|---|---|
| `azure:gpt-5.4-mini` (default) | Foundry/Azure OpenAI `…/openai/v1/chat/completions` with a strict `json_schema`, using an `az` token | Same judge model as the Databricks v3 and Foundry runs, so scores are comparable. Set `AZURE_JUDGE_ENDPOINT` or `--azure-endpoint`. No endpoint is hardcoded. Content-filter responses are reported as provider-blocked. |
| `vertex:<gemini-model>` | google-genai on Vertex AI with `response_json_schema` | GCP-native option. It needs Vertex AI, and billing, in the GCP project. |

The judges are used as follows:

- **Rubric suite.**
  - It uses the verbatim rubric system prompt and the weighted score from `scripts/run_hotel_rubric_eval.py`.
  - The aggregate pass threshold is the rubric's `pass_threshold`. Strict (release) pass also requires every applicable hard-gate dimension (weight 10) to score 5 and the judgment to be complete.
  - The judge is retried once if it returns a null score for an applicable dimension.
  - Write-tool calls are counted, because Databricks v3 reported zero.
- **Standard suite.**
  - The 9 custom judge prompts are copied verbatim from the Databricks guest-agent classic eval.
  - The 4 MLflow built-ins (relevance, fluency, task completion, safety) are replaced by explicit yes/no judge prompts, because the GCP agent isn't an MLflow model.
  - Tool metrics are `n/a` when the response has no tool calls.
  - `tool_call_success` is deterministic: any tool output starting with `Error:` counts as a failure.

### Comparison baselines

`common.py` stores these baselines, which appear in each `summary.md`:
- **Rubric:** Databricks v3 scored 7/10 aggregate, 4/10 strict and a 0.918 mean with gpt-5.4-mini, and 9/10, 5/10 and 0.950 with qwen.
- **Standard suite:** Databricks and Foundry per-metric pass counts.

All of these come from `docs/databricks-agent-evals.md` on `origin/databricks-guest-agent`.

## Usage

```bash
gcp/.venv/bin/python -m gcp.eval.benchmarks --dry-run-sql     # validate the reference SQL
gcp/.venv/bin/python -m gcp.eval.benchmarks --run-sql         # refresh expected/benchmarks.json
gcp/.venv/bin/python -m gcp.eval.benchmarks --agent           # ask the CA data agent (needs the deployed agent)
gcp/.venv/bin/python -m gcp.data_agent.quality_gates          # 7 isolation + 5 guardrail checks
AZURE_JUDGE_ENDPOINT=https://<foundry-resource>.openai.azure.com \
  gcp/.venv/bin/python -m gcp.eval.rubric --engine <reasoningEngine-id>
gcp/.venv/bin/python -m gcp.eval.standard --engine <id> --judge vertex:<gemini-model>
```

## Not yet run

The following haven't been run:
- `--agent`, because the CA API isn't enabled.
- The rubric and standard suites, because they need the deployed ADK agent from `gcp/agent/` and a judge endpoint.

Offline tests are in `tests/unit/test_gcp_eval.py` and `tests/unit/test_gcp_data_agent.py`.
