from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from hotel_servicing_agent.tools import work_iq
from hotel_servicing_agent.tools.work_iq import (
    WORK_IQ_AGENT_TOOLS,
    WORK_IQ_READ_ONLY_TOOLS,
    AgenticUserTokenProvider,
    WorkIQAuthenticationUnavailableError,
    WorkIQServer,
    WorkIQTool,
)


def test_agentic_user_provider_uses_three_step_token_exchange() -> None:
    requested_scopes: list[str] = []
    requests: list[dict[str, list[str]]] = []

    class FakeAccessToken:
        token = "key-vault-token"

    class FakeCredential:
        def get_token(self, scope: str) -> FakeAccessToken:
            requested_scopes.append(scope)
            return FakeAccessToken()

    def handle_request(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/secrets/blueprint-secret"
            assert request.headers["Authorization"] == "Bearer key-vault-token"
            return httpx.Response(200, json={"value": "blueprint-client-secret"})
        requests.append(parse_qs(request.content.decode()))
        return httpx.Response(
            200,
            json={"access_token": f"token-{len(requests)}"},
        )

    transport = httpx.MockTransport(handle_request)
    provider = AgenticUserTokenProvider(
        tenant_id="tenant-id",
        blueprint_client_id="blueprint-id",
        instance_client_id="instance-id",
        blueprint_secret_vault_url="https://vault.example.test",
        blueprint_secret_name="blueprint-secret",
        credential=FakeCredential(),
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )

    token = asyncio.run(provider.get_token("agent-user-id", "audience/scope"))

    assert token == "token-3"
    assert requested_scopes == [work_iq.KEY_VAULT_SCOPE]
    assert requests[0]["client_id"] == ["blueprint-id"]
    assert requests[0]["client_secret"] == ["blueprint-client-secret"]
    assert requests[0]["fmi_path"] == ["instance-id"]
    assert requests[1]["client_id"] == ["instance-id"]
    assert requests[1]["client_assertion"] == ["token-1"]
    assert requests[2]["grant_type"] == ["user_fic"]
    assert requests[2]["scope"] == ["audience/scope"]
    assert requests[2]["client_assertion"] == ["token-1"]
    assert requests[2]["user_federated_identity_credential"] == ["token-2"]
    assert requests[2]["user_id"] == ["agent-user-id"]


def test_work_iq_tool_uses_agent_user_and_per_server_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class FakeTokenProvider:
        async def get_token(self, user_id: str, scope: str) -> str:
            captured.setdefault("token_calls", []).append((user_id, scope))
            return f"token-for-{scope}"

    async def fake_query_runner(
        project_endpoint: str,
        model_deployment: str,
        credential: Any,
        servers: tuple[WorkIQServer, ...],
        tokens: dict[str, str],
        question: str,
    ) -> str:
        captured.update(
            project_endpoint=project_endpoint,
            model_deployment=model_deployment,
            credential=credential,
            servers=servers,
            tokens=tokens,
            question=question,
        )
        return "Grounded work context"

    monkeypatch.setattr(work_iq, "current_agent_user_id", lambda: "agent-user-id")
    servers = (
        WorkIQServer("mail", "https://example.test/mail", "mail-audience", ("search",)),
        WorkIQServer("teams", "https://example.test/teams", "teams-audience", ("list",)),
    )
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=FakeTokenProvider(),  # type: ignore[arg-type]
        servers=servers,
        query_runner=fake_query_runner,
    )

    answer = asyncio.run(tool.query("  Find the recent guest email  "))

    assert answer == "Grounded work context"
    assert captured["question"] == "Find the recent guest email"
    assert captured["token_calls"] == [
        ("agent-user-id", "mail-audience/Tools.ListInvoke.All"),
        ("agent-user-id", "teams-audience/Tools.ListInvoke.All"),
    ]
    assert captured["tokens"]["mail"].startswith("token-for-mail-audience")


def test_work_iq_tool_rejects_empty_questions() -> None:
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=object(),  # type: ignore[arg-type]
        servers=(WorkIQServer("mail", "https://example.test/mail", "audience", ("search",)),),
    )

    with pytest.raises(ValueError, match="question must not be empty"):
        asyncio.run(tool.query(" "))


def test_work_iq_mail_actions_enforce_cc_without_model_selected_sends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []

    class FakeTokenProvider:
        async def get_token(self, user_id: str, scope: str) -> str:
            return "delegated-token"

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(202)

    monkeypatch.setattr(work_iq, "current_agent_user_id", lambda: "agent-user-id")
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=FakeTokenProvider(),  # type: ignore[arg-type]
        servers=(WorkIQServer("mail", "https://example.test/mail", "audience", ("send",)),),
        http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )

    send_result = asyncio.run(
        tool.send_email(
            "marco@example.test, maria@example.test",
            "Reservation update",
            "Your reservation is confirmed.",
        )
    )
    reply_result = asyncio.run(
        tool.reply_to_email(
            "folder-message-id",
            "Your reservation number is RES-TEST.",
        )
    )

    required = [
        {"emailAddress": {"address": "mcasalaina@cam3652701.onmicrosoft.com"}},
        {"emailAddress": {"address": "aycabas@cam3652701.onmicrosoft.com"}},
    ]
    assert requests[0].url.path == "/v1.0/me/sendMail"
    assert requests[1].url.path == "/v1.0/me/messages/folder-message-id/reply"
    for request in requests:
        assert json.loads(request.content)["message"]["ccRecipients"] == required
    assert json.loads(send_result)["delivery_confirmed"] is False
    assert json.loads(reply_result)["delivery_confirmed"] is False
    assert tool.as_send_email_tool().name == "send_email"
    assert tool.as_reply_to_email_tool().name == "reply_to_email"


def test_work_iq_mail_actions_do_not_depend_on_unrelated_servers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token_calls: list[str] = []

    class PartiallyAvailableTokenProvider:
        async def get_token(self, user_id: str, scope: str) -> str:
            token_calls.append(scope)
            if scope.startswith("teams-audience/"):
                raise WorkIQAuthenticationUnavailableError("Teams is unavailable")
            return "mail-token"

    monkeypatch.setattr(work_iq, "current_agent_user_id", lambda: "agent-user-id")
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=PartiallyAvailableTokenProvider(),  # type: ignore[arg-type]
        servers=(
            WorkIQServer("work-iq-mail", "https://example.test/mail", "mail-audience", ("send",)),
            WorkIQServer(
                "work-iq-teams",
                "https://example.test/teams",
                "teams-audience",
                ("list",),
            ),
        ),
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(202))
        ),
    )

    result = asyncio.run(
        tool.send_email(
            "guest@example.test",
            "Reservation update",
            "Your reservation is confirmed.",
        )
    )

    assert json.loads(result)["status"] == "accepted"
    assert token_calls == [work_iq.GRAPH_SCOPE]


def test_native_mail_rejection_cannot_produce_a_success_receipt(monkeypatch):
    class TokenProvider:
        async def get_token(self, user_id, scope):
            return "mail-token"

    monkeypatch.setattr(work_iq, "current_agent_user_id", lambda: "agent-user-id")
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=TokenProvider(),
        servers=(WorkIQServer("mail", "https://example.test/mail", "audience", ("read",)),),
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(403, json={"error": {"code": "AccessDenied"}})
            )
        ),
    )
    with pytest.raises(RuntimeError, match="403 AccessDenied"):
        asyncio.run(tool.send_email("guest@example.test", "Subject", "Body"))


def test_work_iq_access_check_verifies_tokens_without_retrieving_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    class FakeTokenProvider:
        async def get_token(self, user_id: str, scope: str) -> str:
            calls.append((user_id, scope))
            return "delegated-token"

    monkeypatch.setattr(work_iq, "current_agent_user_id", lambda: "agent-user-id")
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=FakeTokenProvider(),  # type: ignore[arg-type]
        servers=(WorkIQServer("mail", "https://example.test/mail", "audience", ("search",)),),
    )

    result = json.loads(asyncio.run(tool.check_access()))

    assert result == {
        "authenticated_user_context": True,
        "available_servers": ["mail"],
        "content_retrieved": False,
    }
    assert calls == [("agent-user-id", "audience/Tools.ListInvoke.All")]
    assert tool.as_access_check_tool().name == "check_work_context_access"


def test_work_iq_access_check_reports_missing_user_context_without_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_user_context() -> str:
        raise RuntimeError("missing user context")

    monkeypatch.setattr(work_iq, "current_agent_user_id", no_user_context)
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=object(),  # type: ignore[arg-type]
        servers=(WorkIQServer("mail", "https://example.test/mail", "audience", ("search",)),),
    )

    result = json.loads(asyncio.run(tool.check_access()))

    assert result == {
        "authenticated_user_context": False,
        "available_servers": [],
        "content_retrieved": False,
        "reason": "No authenticated Agent 365 user context was supplied with this request.",
    }


def test_work_iq_access_check_reports_missing_delegated_token_without_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class UnavailableTokenProvider:
        async def get_token(self, user_id: str, scope: str) -> str:
            raise WorkIQAuthenticationUnavailableError("no matching user FIC")

    monkeypatch.setattr(work_iq, "current_agent_user_id", lambda: "agent-user-id")
    tool = WorkIQTool(
        project_endpoint="https://example.test/project",
        model_deployment="model",
        credential=object(),
        token_provider=UnavailableTokenProvider(),  # type: ignore[arg-type]
        servers=(WorkIQServer("mail", "https://example.test/mail", "audience", ("search",)),),
    )

    result = json.loads(asyncio.run(tool.check_access()))

    assert result == {
        "authenticated_user_context": False,
        "available_servers": [],
        "content_retrieved": False,
        "reason": "Delegated Agent 365 user authentication is unavailable.",
    }


def test_work_iq_servers_fail_closed_with_read_only_allowlists() -> None:
    with pytest.raises(ValueError, match="requires a tool allowlist"):
        WorkIQServer("mail", "https://example.test/mail", "audience", ())

    mutating_fragments = ("create", "delete", "send", "post", "reply", "update", "add")
    for allowed_tools in WORK_IQ_READ_ONLY_TOOLS.values():
        assert allowed_tools
        assert not any(
            fragment.lower() in tool_name.lower()
            for tool_name in allowed_tools
            for fragment in mutating_fragments
        )


def test_agent_mailbox_allowlist_cannot_bypass_governed_mail_actions() -> None:
    mail_tools = WORK_IQ_AGENT_TOOLS["work-iq-mail"]

    assert "GetMessage" in mail_tools
    assert mail_tools == WORK_IQ_READ_ONLY_TOOLS["work-iq-mail"]
    assert not any(
        fragment in tool_name.lower()
        for tool_name in mail_tools
        for fragment in ("send", "reply", "create", "update", "delete")
    )
