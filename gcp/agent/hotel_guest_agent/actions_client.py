"""Client for the hotel actions Cloud Run service (gcp/actions)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

IdTokenProvider = Callable[[str], str]
HttpPost = Callable[[str, dict[str, str], dict[str, Any]], tuple[int, dict[str, Any]]]


def google_id_token(audience: str) -> str:
    from google.auth.transport.requests import Request
    from google.oauth2 import id_token

    return id_token.fetch_id_token(Request(), audience)


def requests_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    import requests

    response = requests.post(url, headers=headers, json=body, timeout=60)
    try:
        payload = response.json()
    except ValueError:
        payload = {"detail": response.text[:2000]}
    return response.status_code, payload


class ActionsServiceError(RuntimeError):
    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(f"Actions service returned {status}: {detail}")
        self.status = status
        self.detail = detail


class ActionsClient:
    def __init__(
        self,
        base_url: str,
        audience: str,
        token_provider: IdTokenProvider = google_id_token,
        post: HttpPost = requests_post,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._audience = audience
        self._token = token_provider
        self._post = post

    def _call(self, path: str, body: dict[str, Any], user_headers: dict[str, str]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token(self._audience)}", **user_headers}
        status, payload = self._post(f"{self._base}{path}", headers, body)
        if status >= 400:
            raise ActionsServiceError(status, payload.get("detail", payload))
        return payload

    def prepare(self, action_type: str, request: dict[str, Any], user_headers: dict[str, str]) -> dict[str, Any]:
        return self._call(f"/v1/actions/{action_type}:prepare", request, user_headers)

    def commit(
        self, action_type: str, request: dict[str, Any], token: str, user_headers: dict[str, str], mode: str = "sync"
    ) -> dict[str, Any]:
        body = {"request": request, "confirmation_token": token, "mode": mode}
        return self._call(f"/v1/actions/{action_type}:commit", body, user_headers)
