"""Minimal async HTTP interface so the token exchange and agent calls can be tested offline."""

from __future__ import annotations

import json
from typing import AsyncIterator, Protocol

import aiohttp


class HttpError(Exception):
    def __init__(self, status: int, reason: str):
        # Only the status and a short reason are kept; response bodies may echo request data.
        super().__init__(f"HTTP {status}: {reason}")
        self.status = status


class HttpClient(Protocol):
    async def post_form(self, url: str, data: dict, headers: dict | None = None) -> dict: ...

    async def post_json(self, url: str, body: dict, headers: dict | None = None) -> dict: ...

    def stream_lines(self, url: str, body: dict, headers: dict | None = None) -> AsyncIterator[str]: ...


def _reason(text: str) -> str:
    try:
        error = json.loads(text).get("error", {})
    except (ValueError, AttributeError):
        return "unexpected response"
    if isinstance(error, dict):
        return str(error.get("status") or error.get("code") or "error")[:80]
    return str(error)[:80]


class AiohttpClient:
    def __init__(self, timeout_seconds: float = 120.0, user_agent: str = "hotel-teams-relay/1.0"):
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._user_agent = user_agent
        self._session: aiohttp.ClientSession | None = None

    def _client(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout, headers={"User-Agent": self._user_agent})
        return self._session

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

    async def post_form(self, url: str, data: dict, headers: dict | None = None) -> dict:
        async with self._client().post(url, data=data, headers=headers) as response:
            text = await response.text()
            if response.status >= 400:
                raise HttpError(response.status, _reason(text))
            return json.loads(text)

    async def post_json(self, url: str, body: dict, headers: dict | None = None) -> dict:
        async with self._client().post(url, json=body, headers=headers) as response:
            text = await response.text()
            if response.status >= 400:
                raise HttpError(response.status, _reason(text))
            return json.loads(text) if text.strip() else {}

    async def stream_lines(self, url: str, body: dict, headers: dict | None = None) -> AsyncIterator[str]:
        async with self._client().post(url, json=body, headers=headers) as response:
            if response.status >= 400:
                raise HttpError(response.status, _reason(await response.text()))
            # Split manually: ADK events with tool results can exceed aiohttp's line-length limit.
            buffer = b""
            async for chunk in response.content.iter_chunked(65536):
                buffer += chunk
                *lines, buffer = buffer.split(b"\n")
                for raw in lines:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line:
                        yield line
            tail = buffer.decode("utf-8", errors="replace").strip()
            if tail:
                yield tail
