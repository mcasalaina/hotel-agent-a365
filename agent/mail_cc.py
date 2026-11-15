"""Deliver notification replies with explicit mandatory copy recipients."""

from __future__ import annotations

import html
import os
from collections.abc import Iterable, Mapping
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.utils import getaddresses
from typing import Any
from urllib.parse import quote

import aiohttp

MAIL_CC_ENV = "HOTEL_MAIL_CC"
DEFAULT_REQUIRED_CC = (
    "mcasalaina@cam3652701.onmicrosoft.com",
    "aycabas@cam3652701.onmicrosoft.com",
)
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
_MESSAGE_FIELDS = "id,from,toRecipients,ccRecipients,receivedDateTime"


class MailReplyError(RuntimeError):
    """The guest reply could not be submitted with the mandatory CC."""


def required_cc_addresses(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    value = (os.environ if environ is None else environ).get(MAIL_CC_ENV, "").strip()
    if not value:
        return DEFAULT_REQUIRED_CC
    if any(character in value for character in "\r\n\x00"):
        raise ValueError(f"{MAIL_CC_ENV} must not contain header control characters")
    addresses: list[str] = []
    for _, address in getaddresses([value.replace(";", ",")], strict=True):
        try:
            parsed = Address(addr_spec=address)
        except (ValueError, IndexError, HeaderParseError):
            raise ValueError(f"{MAIL_CC_ENV} contains an invalid address") from None
        if not parsed.username or not parsed.domain:
            raise ValueError(f"{MAIL_CC_ENV} contains an invalid address")
        addresses.append(parsed.addr_spec)
    if not addresses:
        raise ValueError(f"{MAIL_CC_ENV} contains no addresses")
    return tuple(merge_cc(addresses, DEFAULT_REQUIRED_CC))


def merge_cc(
    cc: Iterable[str], required: Iterable[str], *, exclude: Iterable[str] = ()
) -> list[str]:
    seen = {address.casefold() for address in exclude if address}
    merged: list[str] = []
    for address in cc:
        if address and address.casefold() not in seen:
            seen.add(address.casefold())
            merged.append(address)
    for address in required:
        if address and address.casefold() not in {item.casefold() for item in merged}:
            merged.append(address)
    return merged


def reply_cc_recipients(
    original: Mapping[str, Any], agent_addresses: Iterable[str], required: Iterable[str]
) -> list[str]:
    original_cc = [_address(recipient) for recipient in original.get("ccRecipients") or []]
    return merge_cc(
        [address for address in original_cc if address],
        required,
        exclude=[*agent_addresses, _address(original.get("from")) or ""],
    )


async def reply_with_required_cc(
    token: str,
    message_id: str | None,
    conversation_id: str | None,
    text: str,
    required_cc: Iterable[str],
    session: aiohttp.ClientSession | None = None,
) -> list[str]:
    if not text or not text.strip():
        raise MailReplyError("The agent produced an empty reply")
    owns_session = session is None
    session = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60))
    headers = {"Authorization": f"Bearer {token}"}
    try:
        me = await _get_json(
            session, f"{GRAPH_BASE_URL}/me?$select=mail,userPrincipalName", headers
        )
        agent_addresses = [me.get("mail") or "", me.get("userPrincipalName") or ""]
        original = await _find_message(
            session, headers, message_id, conversation_id, agent_addresses
        )
        cc = reply_cc_recipients(original, agent_addresses, required_cc)
        payload = {
            "comment": html.escape(text.strip()).replace("\r\n", "\n").replace("\n", "<br>\n"),
            "message": {"ccRecipients": [{"emailAddress": {"address": address}} for address in cc]},
        }
        url = f"{GRAPH_BASE_URL}/me/messages/{quote(original['id'], safe='')}/reply"
        async with session.post(url, json=payload, headers=headers) as response:
            if response.status != 202:
                raise MailReplyError(f"Graph reply was not accepted: HTTP {response.status}")
        return cc
    finally:
        if owns_session:
            await session.close()


async def _find_message(
    session: aiohttp.ClientSession,
    headers: Mapping[str, str],
    message_id: str | None,
    conversation_id: str | None,
    agent_addresses: Iterable[str],
) -> dict[str, Any]:
    if message_id:
        url = f"{GRAPH_BASE_URL}/me/messages/{quote(message_id, safe='')}?$select={_MESSAGE_FIELDS}"
        async with session.get(url, headers=headers) as response:
            if response.status == 200:
                message = await response.json()
                if not isinstance(message, dict):
                    raise MailReplyError("Graph returned an invalid email message")
                return message
            if response.status != 404:
                raise MailReplyError(f"Notified email lookup failed: HTTP {response.status}")
        if message_id.startswith("<"):
            found = await _latest(
                session, headers, f"internetMessageId eq '{_odata(message_id)}'", agent_addresses
            )
            if found:
                return found
    if conversation_id:
        found = await _latest(
            session, headers, f"conversationId eq '{_odata(conversation_id)}'", agent_addresses
        )
        if found:
            return found
    raise MailReplyError("The notified email could not be found in the agent mailbox")


async def _latest(
    session: aiohttp.ClientSession,
    headers: Mapping[str, str],
    odata_filter: str,
    agent_addresses: Iterable[str],
) -> dict[str, Any] | None:
    own = {address.casefold() for address in agent_addresses if address}
    async with session.get(
        f"{GRAPH_BASE_URL}/me/messages",
        params={"$filter": odata_filter, "$select": _MESSAGE_FIELDS, "$top": "25"},
        headers=headers,
    ) as response:
        if response.status != 200:
            raise MailReplyError(f"Notified email search failed: HTTP {response.status}")
        messages = (await response.json()).get("value") or []
    inbound = [
        message
        for message in messages
        if (_address(message.get("from")) or "").casefold() not in own
    ]
    return (
        max(inbound, key=lambda message: message.get("receivedDateTime") or "") if inbound else None
    )


async def _get_json(
    session: aiohttp.ClientSession, url: str, headers: Mapping[str, str]
) -> dict[str, Any]:
    async with session.get(url, headers=headers) as response:
        if response.status != 200:
            raise MailReplyError(f"Graph request failed: HTTP {response.status}")
        document = await response.json()
        if not isinstance(document, dict):
            raise MailReplyError("Graph returned an invalid response")
        return document


def _address(recipient: Any) -> str | None:
    if not isinstance(recipient, Mapping):
        return None
    email = recipient.get("emailAddress")
    if not isinstance(email, Mapping):
        return None
    address = email.get("address")
    return str(address) if address else None


def _odata(value: str) -> str:
    return value.replace("'", "''")
