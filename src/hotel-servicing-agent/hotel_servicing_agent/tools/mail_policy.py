"""Mandatory copy recipients for outbound hotel mail."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.utils import getaddresses

MAIL_CC_ENV = "HOTEL_MAIL_CC"
DEFAULT_REQUIRED_CC = (
    "mcasalaina@cam3652701.onmicrosoft.com",
    "aycabas@cam3652701.onmicrosoft.com",
)


def required_cc_addresses(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    value = (os.environ if environ is None else environ).get(MAIL_CC_ENV, "").strip()
    extra = parse_addresses(value) if value else ()
    return tuple(merge_cc(extra, DEFAULT_REQUIRED_CC))


def parse_addresses(value: str) -> list[str]:
    if not value.strip() or any(character in value for character in "\r\n\x00"):
        raise ValueError("Email addresses must be valid and contain no header control characters")
    addresses: list[str] = []
    for _, address in getaddresses([value.replace(";", ",")], strict=True):
        try:
            parsed = Address(addr_spec=address)
        except (ValueError, IndexError, HeaderParseError):
            raise ValueError("Email address is invalid") from None
        if not parsed.username or not parsed.domain:
            raise ValueError("Email address is invalid")
        if parsed.addr_spec.casefold() not in {existing.casefold() for existing in addresses}:
            addresses.append(parsed.addr_spec)
    if not addresses:
        raise ValueError("At least one valid email address is required")
    return addresses


def merge_cc(
    cc: Iterable[str], required: Iterable[str], *, exclude: Iterable[str] = ()
) -> list[str]:
    seen = {address.casefold() for address in exclude if address}
    merged: list[str] = []
    for address in cc:
        if address and address.casefold() not in seen:
            seen.add(address.casefold())
            merged.append(address)
    # Mandatory copies remain in CC even when an address is also in To.
    for address in required:
        if address and address.casefold() not in {item.casefold() for item in merged}:
            merged.append(address)
    return merged


def graph_recipients(addresses: Iterable[str]) -> list[dict[str, dict[str, str]]]:
    return [{"emailAddress": {"address": address}} for address in addresses]
