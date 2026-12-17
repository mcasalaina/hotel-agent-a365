"""Offline tests for the GCP Teams relay: user identity, STS exchange, Agent Engine calls, sessions."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gcp" / "teams_relay"))

pytest.importorskip("microsoft_agents.hosting.aiohttp")
jwt = pytest.importorskip("jwt")

from hotel_teams_relay import agent_engine, google_sts, relay  # noqa: E402
from hotel_teams_relay.http import HttpError  # noqa: E402
from hotel_teams_relay.identity import IdentityError, user_from_token  # noqa: E402
from hotel_teams_relay.settings import RelaySettings  # noqa: E402

TENANT = "11111111-1111-1111-1111-111111111111"
APP_ID = "22222222-2222-2222-2222-222222222222"
ENGINE_URL = "https://us-east4-aiplatform.googleapis.com/v1/projects/p/locations/us-east4/reasoningEngines/9"


def entra_token(**overrides) -> str:
    claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "aud": APP_ID,
        "tid": TENANT,
        "oid": "user-oid-1",
        "preferred_username": "guest@contoso.example",
        "name": "Guest One",
        "exp": int(time.time()) + 3600,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, "test-key-not-a-secret-xxxxxxxxxxxx", algorithm="HS256")


def settings(**overrides) -> RelaySettings:
    values = dict(project_id="p", project_number="123", location="us-east4", agent_engine_id="9",
                  tenant_id=TENANT, bot_app_id=APP_ID)
    values.update(overrides)
    return RelaySettings(**values)


class FakeHttp:
    def __init__(self):
        self.calls: list[tuple[str, str, dict, dict]] = []
        self.sessions: dict[str, list[dict]] = {}
        self.stream_events: list[str] = []
        self.fail: dict[str, HttpError] = {}
        self._next = 0

    async def post_form(self, url, data, headers=None):
        self.calls.append(("form", url, data, headers or {}))
        if "sts" in self.fail:
            raise self.fail["sts"]
        return {"access_token": f"google-{data['subject_token'][-6:]}", "token_type": "Bearer", "expires_in": 3600}

    async def post_json(self, url, body, headers=None):
        self.calls.append(("json", url, body, headers or {}))
        if url.startswith("https://iamcredentials"):
            return {"accessToken": "impersonated", "expireTime": "x"}
        method = body["class_method"]
        if method in self.fail:
            raise self.fail[method]
        user = body["input"]["user_id"]
        if method == "async_create_session":
            self._next += 1
            session = {"id": f"s{self._next}", "userId": user, "state": body["input"]["state"],
                       "lastUpdateTime": float(self._next)}
            self.sessions.setdefault(user, []).append(session)
            return {"output": session}
        if method == "async_list_sessions":
            return {"output": {"sessions": self.sessions.get(user, [])}}
        raise AssertionError(method)

    async def stream_lines(self, url, body, headers=None):
        self.calls.append(("stream", url, body, headers or {}))
        if "stream" in self.fail:
            raise self.fail["stream"]
        for line in self.stream_events:
            yield line

    def of(self, kind_or_method):
        return [c for c in self.calls if c[0] == kind_or_method
                or (c[0] == "json" and c[2].get("class_method") == kind_or_method)]


ANSWER_EVENTS = [
    'data: {"author":"hotel","content":{"role":"model","parts":[{"function_call":{"name":"search"}}]}}',
    'data: {"author":"hotel","content":{"role":"user","parts":[{"function_response":{"name":"search"}}]}}',
    'data: {"author":"hotel","partial":true,"content":{"role":"model","parts":[{"text":"The pool"}]}}',
    "",
    ": keep-alive",
    'data: {"author":"hotel","content":{"role":"model","parts":[{"thought":true,"text":"plan"},'
    '{"text":"The pool is open 6 AM to 10 PM."}]}}',
]


def make_relay(http=None, **settings_overrides):
    http = http or FakeHttp()
    s = settings(**settings_overrides)
    exchanger = google_sts.TokenExchanger(http, s.sts_audience, s.invoker_service_account)
    return http, relay.GuestRelay(s, exchanger, agent_engine.AgentEngineClient(http, ENGINE_URL, s.project_id))


# --- identity -------------------------------------------------------------------------------


def test_user_from_token_reads_identity():
    user = user_from_token(entra_token(), tenant_id=TENANT, audience=APP_ID)
    assert (user.oid, user.upn, user.name) == ("user-oid-1", "guest@contoso.example", "Guest One")
    state = user.session_state("principal://x/subject/user-oid-1", "conv-1")
    assert state["teams_conversation_id"] == "conv-1"
    assert state["auth_principal"].endswith("user-oid-1")
    assert not any("token" in key for key in state)


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"tid": "33333333-3333-3333-3333-333333333333"}, "tenant"),
        ({"iss": f"https://sts.windows.net/{TENANT}/"}, "v2"),
        ({"aud": f"api://botid-{APP_ID}"}, "audience"),
        ({"exp": int(time.time()) + 5}, "expired"),
        ({"oid": None}, "oid"),
    ],
)
def test_user_from_token_rejects_wrong_tokens(overrides, reason):
    with pytest.raises(IdentityError, match=reason):
        user_from_token(entra_token(**overrides), tenant_id=TENANT, audience=APP_ID)


def test_user_from_token_rejects_non_jwt():
    with pytest.raises(IdentityError):
        user_from_token("not-a-jwt", tenant_id=TENANT, audience=APP_ID)


# --- settings -------------------------------------------------------------------------------


def test_settings_build_wif_and_engine_names():
    s = RelaySettings.from_env({
        "GOOGLE_CLOUD_PROJECT": "p", "GOOGLE_CLOUD_PROJECT_NUMBER": "123", "AGENT_ENGINE_ID": "9",
        "ENTRA_TENANT_ID": TENANT, "BOT_APP_ID": APP_ID,
    })
    assert s.sts_audience == ("//iam.googleapis.com/projects/123/locations/global/"
                              "workloadIdentityPools/teams-entra/providers/entra-oidc")
    assert s.principal_prefix.endswith("workloadIdentityPools/teams-entra/subject/")
    assert s.agent_engine_url == ENGINE_URL
    with pytest.raises(ValueError, match="BOT_APP_ID"):
        RelaySettings.from_env({"GOOGLE_CLOUD_PROJECT": "p", "GOOGLE_CLOUD_PROJECT_NUMBER": "1",
                                "AGENT_ENGINE_ID": "9", "ENTRA_TENANT_ID": TENANT})


# --- STS ------------------------------------------------------------------------------------


def test_sts_exchange_request_and_cache():
    http = FakeHttp()
    clock = [1000.0]
    exchanger = google_sts.TokenExchanger(http, settings().sts_audience, clock=lambda: clock[0])
    token = entra_token()

    first = asyncio.run(exchanger.google_token(token))
    again = asyncio.run(exchanger.google_token(token))
    assert first is again and len(http.of("form")) == 1

    _kind, url, form, _headers = http.of("form")[0]
    assert url == "https://sts.googleapis.com/v1/token"
    assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:token-exchange"
    assert form["subject_token_type"] == "urn:ietf:params:oauth:token-type:jwt"
    assert form["audience"] == settings().sts_audience
    assert form["subject_token"] == token
    assert token not in repr(first)

    clock[0] += 3600 - 30  # inside the refresh margin
    asyncio.run(exchanger.google_token(token))
    assert len(http.of("form")) == 2


def test_sts_optional_service_account_impersonation():
    http = FakeHttp()
    exchanger = google_sts.TokenExchanger(http, settings().sts_audience, "sa-invoker@p.iam.gserviceaccount.com")
    result = asyncio.run(exchanger.google_token(entra_token()))
    assert result.access_token == "impersonated"
    _kind, url, _body, headers = http.of("json")[0]
    assert "sa-invoker@p.iam.gserviceaccount.com:generateAccessToken" in url
    assert headers["Authorization"].startswith("Bearer google-")


# --- Agent Engine events ---------------------------------------------------------------------


def test_event_text_skips_partial_thoughts_and_tools():
    events = [agent_engine.parse_stream_line(line) for line in ANSWER_EVENTS]
    texts = [agent_engine.event_text(e) for e in events if e]
    assert texts == ["", "", "", "The pool is open 6 AM to 10 PM."]
    assert agent_engine.parse_stream_line('{"content":{"parts":[{"text":"ndjson"}]}}')["content"]
    assert agent_engine.parse_stream_line("data: [DONE]") is None
    assert agent_engine.parse_stream_line("data: {broken") is None


# --- relay turns ----------------------------------------------------------------------------


def test_answer_creates_session_with_identity_and_streams_as_user():
    http, guest_relay = make_relay()
    http.stream_events = ANSWER_EVENTS
    reply = asyncio.run(guest_relay.answer(entra_token(), "conv-1", "When is the pool open?"))
    assert reply == "The pool is open 6 AM to 10 PM."

    create = http.of("async_create_session")[0]
    assert create[1] == ENGINE_URL + ":query"
    state = create[2]["input"]["state"]
    assert create[2]["input"]["user_id"] == "user-oid-1"
    assert state["tenant_id"] == TENANT and state["user_upn"] == "guest@contoso.example"
    assert state["auth_principal"] == settings().principal_prefix + "user-oid-1"

    stream = http.of("stream")[0]
    assert urlparse(stream[1]).path.endswith(":streamQuery")
    assert stream[2]["input"] == {"user_id": "user-oid-1", "session_id": "s1", "message": "When is the pool open?"}
    assert stream[3]["Authorization"].startswith("Bearer google-")
    assert stream[3]["x-goog-user-project"] == "p"


def test_sessions_are_isolated_per_user_and_conversation():
    http, guest_relay = make_relay()
    http.stream_events = ANSWER_EVENTS
    alice = entra_token(oid="alice")
    bob = entra_token(oid="bob")
    for token, conversation in [(alice, "c1"), (alice, "c1"), (alice, "c2"), (bob, "c1")]:
        asyncio.run(guest_relay.answer(token, conversation, "hi"))
    used = [(c[2]["input"]["user_id"], c[2]["input"]["session_id"]) for c in http.of("stream")]
    assert used == [("alice", "s1"), ("alice", "s1"), ("alice", "s2"), ("bob", "s3")]


def test_session_recovered_after_restart_and_reset_starts_new_one():
    http, first = make_relay()
    http.stream_events = ANSWER_EVENTS
    token = entra_token()
    asyncio.run(first.answer(token, "conv-1", "hi"))

    _same_http, restarted = make_relay(http)  # new instance: empty in-memory map
    asyncio.run(restarted.answer(token, "conv-1", "again"))
    assert http.of("stream")[-1][2]["input"]["session_id"] == "s1"
    assert len(http.of("async_create_session")) == 1

    assert asyncio.run(restarted.reset(token, "conv-1")) == relay.RESET_DONE
    asyncio.run(restarted.answer(token, "conv-1", "after reset"))
    assert http.of("stream")[-1][2]["input"]["session_id"] == "s2"

    _again_http, third = make_relay(http)  # a later restart picks the newest session
    asyncio.run(third.answer(token, "conv-1", "later"))
    assert http.of("stream")[-1][2]["input"]["session_id"] == "s2"


def test_missing_session_is_recreated_once():
    http, guest_relay = make_relay()
    http.stream_events = ANSWER_EVENTS
    token = entra_token()
    asyncio.run(guest_relay.answer(token, "conv-1", "hi"))
    calls = {"n": 0}
    original = http.stream_lines

    async def gone_once(url, body, headers=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise HttpError(404, "NOT_FOUND")
        async for line in original(url, body, headers):
            yield line

    http.stream_lines = gone_once
    assert asyncio.run(guest_relay.answer(token, "conv-1", "hi")) == "The pool is open 6 AM to 10 PM."
    assert len(http.of("async_create_session")) == 2


@pytest.mark.parametrize(
    "failure, expected",
    [
        (("sts", HttpError(400, "invalid_grant")), relay.UNAVAILABLE),
        (("stream", HttpError(403, "PERMISSION_DENIED")), relay.NO_ACCESS),
        (("async_list_sessions", HttpError(503, "UNAVAILABLE")), relay.UNAVAILABLE),
    ],
)
def test_failures_return_safe_messages(failure, expected, caplog):
    http, guest_relay = make_relay()
    http.stream_events = ANSWER_EVENTS
    http.fail[failure[0]] = failure[1]
    token = entra_token()
    with caplog.at_level("DEBUG"):
        assert asyncio.run(guest_relay.answer(token, "conv-1", "secret prompt text")) == expected
    assert token not in caplog.text and "secret prompt text" not in caplog.text


def test_wrong_audience_token_asks_to_sign_in_again_without_calling_google():
    http, guest_relay = make_relay()
    reply = asyncio.run(guest_relay.answer(entra_token(aud="other-app"), "c", "hi"))
    assert reply == relay.SIGN_IN_AGAIN and http.calls == []


def test_empty_agent_answer_is_unavailable():
    http, guest_relay = make_relay()
    http.stream_events = ['data: {"content":{"role":"model","parts":[{"function_call":{}}]}}']
    assert asyncio.run(guest_relay.answer(entra_token(), "c", "hi")) == relay.UNAVAILABLE


# --- Bot Framework host ---------------------------------------------------------------------

BOT_ENV = {
    "GOOGLE_CLOUD_PROJECT": "p", "GOOGLE_CLOUD_PROJECT_NUMBER": "123", "AGENT_ENGINE_ID": "9",
    "ENTRA_TENANT_ID": TENANT, "BOT_APP_ID": APP_ID, "BOT_CLIENT_SECRET": "placeholder",
}


def test_messages_endpoint_requires_bot_framework_jwt():
    from aiohttp.test_utils import TestClient, TestServer

    from hotel_teams_relay.app import build_web_app

    async def scenario():
        async with TestClient(TestServer(build_web_app(BOT_ENV))) as client:
            missing = await client.post("/api/messages", json={"type": "message", "text": "hi"})
            statuses = [missing.status]
            # Offline-checkable bad tokens: not a JWT, and a self-signed JWT without a key ID.
            for bad in ("abc.def.ghi", entra_token()):
                response = await client.post("/api/messages", json={"type": "message", "text": "hi"},
                                             headers={"Authorization": "Bearer " + bad})
                statuses.append(response.status)
            statuses.append((await client.get("/healthz")).status)
            return statuses

    assert asyncio.run(scenario()) == [401, 401, 401, 200]


def test_sdk_configuration_uses_bot_app_and_oauth_handler():
    from hotel_teams_relay.bot import create_app_components

    s, agent_app, _adapter, sdk_config, _http = create_app_components(BOT_ENV)
    settings_block = sdk_config["CONNECTIONS"]["SERVICE_CONNECTION"]["SETTINGS"]
    assert settings_block["CLIENTID"] == APP_ID and settings_block["TENANTID"] == TENANT
    handler = agent_app.auth._resolve_handler(s.auth_handler)
    assert handler._handler.abs_oauth_connection_name == "entra-sso"


@pytest.mark.parametrize(
    ("text", "matched"),
    [("sign out", True), ("SignOut", True), (" /signout ", True), ("logout", True),
     ("How do I sign out of the hotel wifi?", False), ("reset", False)],
)
def test_signout_route_matches_only_signout_commands(text, matched):
    from microsoft_agents.hosting.core.app._utils import _matches_text
    from hotel_teams_relay.bot import SIGNOUT_PATTERN

    assert bool(_matches_text(SIGNOUT_PATTERN, text)) is matched


def test_teams_manifest_package(tmp_path):
    spec = importlib.util.spec_from_file_location("make_teams_app", ROOT / "gcp" / "teams" / "make_teams_app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import json
    import zipfile

    out = tmp_path / "app.zip"
    module.main(["--app-id", APP_ID, "--relay-url", "https://hotel-teams-relay-abc.us-east4.run.app",
                 "--output", str(out)])
    with zipfile.ZipFile(out) as package:
        assert sorted(package.namelist()) == ["color.png", "manifest.json", "outline.png"]
        manifest = json.loads(package.read("manifest.json"))
    assert manifest["bots"][0]["botId"] == APP_ID
    assert manifest["webApplicationInfo"] == {"id": APP_ID, "resource": f"api://botid-{APP_ID}"}
    assert "hotel-teams-relay-abc.us-east4.run.app" in manifest["validDomains"]
    assert "token.botframework.com" in manifest["validDomains"]
