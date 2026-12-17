"""Offline tests for the GCP data-agent benchmarks, agent client and judged suites."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from gcp.data_agent.build_agent import datasets  # noqa: E402
from gcp.data_agent.common import load_config  # noqa: E402
from gcp.eval import agent_client, benchmarks, judges, rubric, standard  # noqa: E402

CFG = load_config(ROOT / "gcp" / "config.example.json")
RUBRIC = json.loads((ROOT / "evaluation/hotel-servicing-rubric.json").read_text())


def test_nine_benchmarks_with_reference_sql():
    items = benchmarks.load_benchmarks()
    assert len(items) == 9
    assert sum(i["origin"].startswith("fabric quality-gates") for i in items) == 7
    ds = datasets(CFG)
    for item in items:
        sql = benchmarks.reference_sql(item["name"], ds)
        assert "{" not in sql and sql.lstrip().upper().startswith(("SELECT", "WITH"))
        assert item["expectedTerms"]


def test_missing_terms_matches_verify_genie_semantics():
    assert benchmarks.missing_terms("Completed stays: 117,539.", ["117539"]) == []
    assert benchmarks.missing_terms("ADR is 1175390", ["117539"]) == ["117539"]
    assert benchmarks.missing_terms("hotel scottsdale sonoran resort", ["Hotel Scottsdale Sonoran Resort"]) == []


def test_no_stay_rule_and_score():
    assert benchmarks.no_stay_violations("RES-FAMILY-2026 has no linked stay yet.") == []
    assert benchmarks.no_stay_violations("Stay STY-0000002 has no stay issues") != []
    family = next(b for b in benchmarks.load_benchmarks() if b["name"] == "family-reservation-no-stay")
    answer = "Reservation RES-FAMILY-2026 for guest GST-000001 has no linked stay, maintenance request or work order."
    assert not benchmarks.missing_terms(answer, family["expectedTerms"])
    assert benchmarks.score(family, answer, True)["passed"]
    assert not benchmarks.score(family, answer, False)["passed"]


def test_reference_match_fraction():
    rows = [{"folio_id": "FOL-0000001", "amount": "15.00", "status": "open", "note": None}]
    assert benchmarks.reference_match("FOL-0000001 has an open dispute of 15.00", rows) == 1.0
    assert benchmarks.reference_match("FOL-0000001 is open", rows) == pytest.approx(2 / 3, abs=1e-4)
    assert benchmarks.reference_match("x", []) is None


def test_collapse_pairs_tool_calls_and_skips_partials():
    lines = [
        'data: {"content": {"role": "model", "parts": [{"function_call": {"id": "c1", "name": "query_data", "args": {"q": "pool"}}}]}}',
        "",
        'data: {"content": {"role": "user", "parts": [{"function_response": {"id": "c1", "name": "query_data", "response": {"rows": 1, "citations": ["doc"]}}}]}}',
        'data: {"partial": true, "content": {"role": "model", "parts": [{"text": "Pool "}]}}',
        'data: {"content": {"role": "model", "parts": [{"text": "Pool hours are 07:00-21:00."}]}}',
    ]
    result = agent_client.collapse(agent_client.iter_events(lines))
    assert result["text"] == "Pool hours are 07:00-21:00."
    assert result["tool_calls"] == [{"id": "c1", "name": "query_data", "args": {"q": "pool"},
                                     "output": {"rows": 1, "citations": ["doc"]}}]
    assert result["citations"] == ["doc"]
    items = agent_client.as_judged_output(result)
    assert [i["type"] for i in items] == ["function_call", "function_call_output", "message"]
    assert json.loads(items[1]["output"]) == {"rows": 1, "citations": ["doc"]}


def test_collapse_pairs_responses_without_ids_by_name():
    events = [{"content": {"parts": [{"functionCall": {"name": "lookup", "args": {}}}]}},
              {"content": {"parts": [{"functionResponse": {"name": "lookup", "response": "ok"}}]}}]
    calls = agent_client.collapse(events)["tool_calls"]
    assert len(calls) == 1 and calls[0]["output"] == "ok"


def test_engine_resource_forms():
    full = "projects/p/locations/us-east4/reasoningEngines/123"
    assert agent_client.engine_resource(CFG, full) == full
    assert agent_client.engine_resource(CFG, "123").endswith(f"/locations/{CFG['region']}/reasoningEngines/123")


class FakeJudge:
    name = "fake"

    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def judge(self, system, user, schema, schema_name):
        self.calls.append((system, user, schema_name))
        return self.responses.pop(0)


def _dims(score):
    return [{"id": d["id"], "applicable": True, "score": score, "reason": "r"} for d in RUBRIC["definition"]["dimensions"]]


@pytest.fixture
def work_dir():
    path = ROOT / "gcp/eval/results/_pytest"
    shutil.rmtree(path, ignore_errors=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_rubric_weighted_score_and_retry(work_dir):
    tmp_path = work_dir
    assert len(RUBRIC["definition"]["dimensions"]) == 20
    assert rubric.weighted_score(RUBRIC, _dims(5)) == 1.0
    assert rubric.weighted_score(RUBRIC, _dims(1)) == 0.0
    bad = _dims(5)
    bad[0]["score"] = None
    judge = FakeJudge([{"reason": "x", "dimension_scores": bad}, {"reason": "ok", "dimension_scores": _dims(4)}])
    case = {"case_id": "c1", "query": "q", "expected_behavior": "e"}
    item = rubric.judge_case(judge, RUBRIC, case, [], tmp_path)
    assert len(judge.calls) == 2 and item["results"][0]["score"] == 0.75
    assert item["results"][0]["passed"] == (0.75 >= RUBRIC["definition"]["pass_threshold"])
    assert rubric.judge_case(FakeJudge([]), RUBRIC, case, [], tmp_path) == item  # cached


def test_standard_metrics():
    assert len(standard.METRICS) == 13
    plain = [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hi"}]}]
    assert standard.score_metric("tool_call_accuracy", FakeJudge([]), "q", plain, "")["value"] == "n/a"
    failing = [{"type": "function_call", "call_id": "1", "name": "t", "arguments": "{}"},
               {"type": "function_call_output", "call_id": "1", "output": "Error: boom"}] + plain
    assert standard.score_metric("tool_call_success", FakeJudge([]), "q", failing, "")["value"] == "no"
    custom = next(iter(standard.CUSTOM))
    judge = FakeJudge([{"score": 4, "rationale": "fine"}])
    result = standard.score_metric(custom, judge, "where is the pool?", failing, "CTX")
    assert result["value"] == 4 and "{{" not in judge.calls[0][1] and "where is the pool?" in judge.calls[0][1]
    counts = standard.summarize({"a": {"m": {"value": 4}}, "b": {"m": {"value": "n/a"}}, "c": {"m": {"value": "no"}},
                                 "d": {}}, ("m",))
    assert counts["m"] == {"passed": 1, "failed": 1, "n/a": 1, "missing": 1}


def test_azure_judge_request_body_requires_endpoint(monkeypatch):
    monkeypatch.delenv("AZURE_JUDGE_ENDPOINT", raising=False)
    with pytest.raises(ValueError):
        judges.AzureOpenAIJudge("gpt-5.4-mini", http=object())
    judge = judges.AzureOpenAIJudge("gpt-5.4-mini", endpoint="https://example.invalid/", http=object(),
                                    token_provider=lambda: "t")
    body = judge.request_body("s", "u", {"type": "object"}, "n")
    assert body["model"] == "gpt-5.4-mini"
    assert body["response_format"]["json_schema"] == {"name": "n", "strict": True, "schema": {"type": "object"}}
