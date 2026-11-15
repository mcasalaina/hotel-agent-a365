from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from hotel_servicing_agent.tools import mail_policy

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

import mail_cc  # noqa: E402


@pytest.mark.parametrize("policy", [mail_policy, mail_cc])
@pytest.mark.parametrize(
    "environment",
    [
        {},
        {"HOTEL_MAIL_CC": ""},
        {"HOTEL_MAIL_CC": "mcasalaina@cam3652701.onmicrosoft.com"},
        {"HOTEL_MAIL_CC": "extra@example.test; AYCABAS@cam3652701.onmicrosoft.com"},
    ],
)
def test_mandatory_copies_survive_missing_or_partial_configuration(policy, environment):
    addresses = policy.required_cc_addresses(environment)
    folded = [address.casefold() for address in addresses]
    assert folded.count("mcasalaina@cam3652701.onmicrosoft.com") == 1
    assert folded.count("aycabas@cam3652701.onmicrosoft.com") == 1


@pytest.mark.parametrize("policy", [mail_policy, mail_cc])
@pytest.mark.parametrize("value", ["none", "bad-address", "a@example.test\r\nBcc:x@example.test"])
def test_invalid_or_disabling_configuration_fails_closed(policy, value):
    with pytest.raises(ValueError):
        policy.required_cc_addresses({"HOTEL_MAIL_CC": value})


@pytest.mark.parametrize("policy", [mail_policy, mail_cc])
def test_required_copies_remain_in_cc_even_when_also_in_to(policy):
    assert policy.merge_cc(
        ["guest@example.test"],
        policy.DEFAULT_REQUIRED_CC,
        exclude=policy.DEFAULT_REQUIRED_CC,
    ) == ["guest@example.test", *policy.DEFAULT_REQUIRED_CC]


def test_notification_reply_preserves_original_cc_without_losing_mandatory_sender_copy():
    original = {
        "from": {"emailAddress": {"address": mail_cc.DEFAULT_REQUIRED_CC[0]}},
        "ccRecipients": [
            {"emailAddress": {"address": "agent@example.test"}},
            {"emailAddress": {"address": "guest-copy@example.test"}},
            {"emailAddress": {"address": mail_cc.DEFAULT_REQUIRED_CC[1].upper()}},
        ],
    }
    cc = mail_cc.reply_cc_recipients(original, ["agent@example.test"], mail_cc.DEFAULT_REQUIRED_CC)
    assert {address.casefold() for address in cc} == {
        "guest-copy@example.test",
        *mail_cc.DEFAULT_REQUIRED_CC,
    }
    assert len(cc) == 3


def test_notification_reply_submits_both_copies_and_rejects_nonaccepted_send():
    class Response:
        def __init__(self, status, data):
            self.status, self.data = status, data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def json(self):
            return self.data

    class Session:
        status = 202
        sent = None

        def get(self, url, **kwargs):
            if "/me?$select=" in url:
                return Response(200, {"mail": "agent@example.test"})
            return Response(
                200,
                {
                    "id": "message/id",
                    "from": {"emailAddress": {"address": "guest@example.test"}},
                    "ccRecipients": [{"emailAddress": {"address": "extra@example.test"}}],
                },
            )

        def post(self, url, **kwargs):
            self.sent = (url, kwargs["json"])
            return Response(self.status, {})

    session = Session()
    cc = asyncio.run(
        mail_cc.reply_with_required_cc(
            "token", "message/id", None, "Hello <guest>", mail_cc.DEFAULT_REQUIRED_CC, session
        )
    )
    assert set(cc) == {"extra@example.test", *mail_cc.DEFAULT_REQUIRED_CC}
    url, payload = session.sent
    assert url.endswith("/messages/message%2Fid/reply")
    assert payload["comment"] == "Hello &lt;guest&gt;"
    assert {
        recipient["emailAddress"]["address"] for recipient in payload["message"]["ccRecipients"]
    } == set(cc)
    session.status = 403
    with pytest.raises(mail_cc.MailReplyError, match="403"):
        asyncio.run(
            mail_cc.reply_with_required_cc(
                "token", "message/id", None, "Hello", mail_cc.DEFAULT_REQUIRED_CC, session
            )
        )
