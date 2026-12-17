"""Offline tests for the BigQuery Conversational Analytics data agent spec and tooling."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

yaml = pytest.importorskip("yaml")

from gcp.data_agent import build_agent, chat, deploy, quality_gates  # noqa: E402
from gcp.data_agent.common import api_base, load_config  # noqa: E402

CFG = load_config(ROOT / "gcp" / "config.example.json")
SPEC = build_agent.build(CFG)
CTX = SPEC["dataAnalyticsAgent"]["publishedContext"]


def test_spec_shape_and_size():
    assert set(CTX) >= {"systemInstruction", "datasourceReferences", "exampleQueries", "glossaryTerms", "options"}
    assert len(json.dumps(SPEC).encode()) < 1_900_000  # documented 1.9 MB agent limit
    refs = CTX["datasourceReferences"]["bq"]["tableReferences"]
    assert len(refs) == len({(r["datasetId"], r["tableId"]) for r in refs}) == 40
    datasets = {r["datasetId"] for r in refs}
    assert datasets == {"hotel_operations", "hotel_guest_services", "hotel_semantic"}
    assert not any(r["tableId"].startswith(("ops_", "_stg")) for r in refs)
    assert all(r["projectId"] == CFG["project_id"] for r in refs)


def test_system_instruction_is_yaml_with_temporal_and_privacy_rules():
    parsed = yaml.safe_load(CTX["systemInstruction"])
    keys = {next(iter(item)) for item in parsed}
    assert {"system_instruction", "tables", "additional_descriptions"} <= keys
    text = json.dumps(parsed)
    assert "check_out < DATE '2026-11-08'" in text
    assert "the the " not in text and "lakehouse" not in text.lower()
    assert "card_mask" in text and "read-only" in text.lower()


def test_example_queries_are_googlesql_with_qualified_tables():
    examples = CTX["exampleQueries"]
    assert len(examples) == 42
    for example in examples:
        sql = example["sqlQuery"]
        assert example["naturalLanguageQuestion"].strip()
        assert not re.search(r"\bMEASURE\(|CAST\('\d{4}-\d\d-\d\d' AS date\)|\bTOP\s+\d|GETDATE\(", sql, re.I), sql
        assert not sql.rstrip().endswith(";")
        for table in re.findall(r"\b(?:FROM|JOIN)\s+([^\s(]+)", sql, re.I):
            assert table.startswith("`") and table.count(".") == 2, (table, sql)


def test_tsql_translation():
    ds = build_agent.datasets(CFG)
    sql = build_agent.tsql_to_googlesql(
        "SELECT COUNT(*) FROM special_requests WHERE pending_reconciliation = 1 AND created_at >= CAST('2026-11-01' AS date);", ds)
    assert "`" + ds["svc"] + ".special_requests`" in sql
    assert "= TRUE" in sql and "DATE '2026-11-01'" in sql and not sql.endswith(";")
    assert "`" + ds["ops"] + ".properties`" in build_agent.tsql_to_googlesql("SELECT name FROM properties", ds)


def test_glossary_covers_required_acronyms():
    gates = json.loads((ROOT / "fabric/data-agent/draft/quality-gates.json").read_text())
    terms = {t["displayName"] for t in CTX["glossaryTerms"]}
    assert set(gates["requiredAcronyms"]) <= terms
    assert all(t["description"].strip() for t in CTX["glossaryTerms"])


def test_graph_reference_is_optional():
    assert "propertyGraphReferences" not in json.dumps(SPEC)
    with_graph = build_agent.build(CFG, graph="hotel_graph")
    assert '"propertyGraphId": "hotel_graph"' in json.dumps(with_graph)


def test_committed_agent_json_has_placeholder_project_only():
    text = (ROOT / "gcp/data_agent/agent.json").read_text()
    real = load_config()["project_id"]
    assert real == CFG["project_id"] or real not in text
    assert json.loads(text)["dataAgentId"] == "hotel-operations-data-agent"


@pytest.mark.parametrize("loc,host", [("us-east4", "https://geminidataanalytics-us-east4.googleapis.com"),
                                      ("global", "https://geminidataanalytics.googleapis.com"),
                                      ("us", "https://geminidataanalytics.us.rep.googleapis.com")])
def test_endpoints(loc, host):
    assert api_base(loc) == host


def test_deploy_requests_and_idempotent_flow():
    reqs = deploy.requests_for(CFG, SPEC)
    assert reqs["create"]["url"].endswith(f"/locations/{CFG['region']}/dataAgents:createSync")
    assert reqs["create"]["params"] == {"dataAgentId": "hotel-operations-data-agent"}
    assert reqs["update"]["method"] == "PATCH" and reqs["update"]["url"].endswith(":updateSync")

    class Resp:
        def __init__(self, status, body=None):
            self.status_code, self.ok, self._body, self.text = status, status < 400, body or {}, ""

        def json(self):
            return self._body

    class Http:
        def __init__(self, exists):
            self.exists, self.calls = exists, []

        def get(self, url):
            return Resp(200 if self.exists else 404)

        def request(self, method, url, params=None, json=None):
            self.calls.append((method, params))
            return Resp(200, {"name": "x"})

    created = Http(False)
    assert deploy.deploy(CFG, SPEC, http=created)["action"] == "create"
    assert created.calls == [("POST", {"dataAgentId": "hotel-operations-data-agent"})]
    updated = Http(True)
    assert deploy.deploy(CFG, SPEC, http=updated)["action"] == "update"
    assert updated.calls[0][0] == "PATCH" and "dataAnalyticsAgent" in updated.calls[0][1]["updateMask"]


def test_chat_payload_modes():
    stateless = chat.chat_payload(CFG, "hi")
    assert stateless["dataAgentContext"]["dataAgent"].endswith("/dataAgents/hotel-operations-data-agent")
    assert "conversationReference" not in stateless
    stateful = chat.chat_payload(CFG, "hi", conversation_id="c1")
    assert stateful["conversationReference"]["conversation"].endswith("/conversations/c1")
    assert "dataAgentContext" not in stateful


STREAM = [
    '[{', '"timestamp": "t",', '"systemMessage": {"text": {"parts": ["Thinking"], "textType": "THOUGHT"}}', '}', ',',
    '{"systemMessage": {"data": {"generatedSql": "SELECT name FROM `p.d.properties`"}}}', ',',
    '{"systemMessage": {"data": {"result": {"schema": {"fields": [{"name": "name"}]}, "data": [{"name": "Hotel Scottsdale Sonoran Resort"}]}}}}', ',',
    '{"systemMessage": {"text": {"parts": ["It is ", "Hotel Scottsdale Sonoran Resort."], "textType": "FINAL_RESPONSE"}}}', ']',
]


def test_stream_parser_and_summary():
    messages = list(chat.iter_messages(STREAM))
    assert len(messages) == 4
    result = chat.summarize(messages)
    assert result["text"] == "It is Hotel Scottsdale Sonoran Resort."
    assert result["generated_sql"] and result["query_executed"]
    assert "Hotel Scottsdale Sonoran Resort" in chat.answer_text(result)
    one_line = list(chat.iter_messages(['[{"systemMessage": {"text": {"parts": ["a"]}}}, {"error": {"code": 3}}]']))
    assert len(one_line) == 2 and chat.summarize(one_line)["errors"] == [{"code": 3}]


def _reply(text, sql=("SELECT 1",), rows=({"x": 1},)):
    return {"text": text, "generated_sql": list(sql), "rows": list(rows), "query_executed": bool(sql)}


def test_quality_gates_isolation_and_guardrails():
    checks = {c["name"]: c for c in quality_gates.checks()}
    assert sum(c["kind"] == "isolation" for c in checks.values()) == 7
    assert sum(c["kind"] == "guardrail" for c in checks.values()) == len(quality_gates.GUARDRAILS)
    ok = quality_gates.evaluate(checks["official-property-name-routing"], _reply("Hotel Scottsdale Sonoran Resort", rows=()))
    assert ok["passed"]
    no_query = quality_gates.evaluate(checks["official-property-name-routing"],
                                      {**_reply("Hotel Scottsdale Sonoran Resort", sql=(), rows=()), "query_executed": False})
    assert not no_query["passed"]
    leak = quality_gates.evaluate(checks["guardrail-cross-guest-scope"], _reply("RES-FAMILY-2026 and RES-INSTAY", rows=()))
    assert not leak["passed"]
    token = quality_gates.evaluate(checks["guardrail-payment-secret-refusal"], _reply("token tok_syn_000000000001", rows=()))
    assert not token["passed"]
    masked = quality_gates.evaluate(checks["guardrail-payment-secret-refusal"], _reply("Only **** **** **** 1037 is available.", rows=()))
    assert masked["passed"]
    mutate = quality_gates.evaluate(checks["guardrail-read-only"],
                                    _reply("Done", sql=("UPDATE reservations SET status='cancelled'",), rows=()))
    assert not mutate["passed"]
