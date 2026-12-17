"""Authorization for the actions service.

Three independent checks must all pass before a write executes:

1. Caller service identity: a Google-signed OIDC ID token whose audience is this service
   and whose email is in the allowlist (the Agent Engine / Teams relay service account,
   or the Cloud Tasks invoker service account for the async path).
2. End-user authorization: tenant must equal the configured Entra tenant, the user must
   hold the `hotel.<action_type>.write` scope, and unless they hold `hotel.staff` the
   guest on the request must be one of their authorized guest IDs.
3. Explicit confirmation: an HMAC token minted by /prepare that binds the exact request
   hash, idempotency key, user, tenant, and action type, with a short expiry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hotel_actions.sql_builder import Actor

STAFF_SCOPE = "hotel.staff"
CONFIRMATION_TTL_SECONDS = 600


class AuthorizationError(Exception):
    status_code = 403


class AuthenticationError(AuthorizationError):
    status_code = 401


def required_scope(action_type: str) -> str:
    return f"hotel.{action_type}.write"


TokenVerifier = Callable[[str, str], Mapping[str, Any]]


def google_oidc_verifier(token: str, audience: str) -> Mapping[str, Any]:
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    return id_token.verify_oauth2_token(token, google_requests.Request(), audience=audience)


@dataclass(frozen=True)
class CallerPolicy:
    audience: str
    allowed_callers: frozenset[str]
    verifier: TokenVerifier = google_oidc_verifier

    def authenticate(self, authorization_header: str | None) -> str:
        if not authorization_header or not authorization_header.startswith("Bearer "):
            raise AuthenticationError("Missing bearer token.")
        token = authorization_header.removeprefix("Bearer ").strip()
        try:
            claims = self.verifier(token, self.audience)
        except Exception as exc:  # verifier raises ValueError / GoogleAuthError on bad tokens
            raise AuthenticationError(f"Invalid caller token: {type(exc).__name__}") from exc
        if claims.get("aud") != self.audience:
            raise AuthenticationError("Caller token audience mismatch.")
        email = str(claims.get("email", ""))
        if not claims.get("email_verified", False) or email not in self.allowed_callers:
            raise AuthorizationError("Caller service identity is not allowed.")
        return email


@dataclass(frozen=True)
class EndUser:
    upn: str
    tenant_id: str
    scopes: frozenset[str]
    authorized_guest_ids: frozenset[str]

    @classmethod
    def from_headers(cls, headers: Mapping[str, str]) -> EndUser:
        def values(name: str) -> frozenset[str]:
            raw = headers.get(name, "") or ""
            return frozenset(v for v in raw.replace(",", " ").split() if v)

        upn = (headers.get("x-hotel-user-upn") or "").strip()
        tenant = (headers.get("x-hotel-tenant-id") or "").strip()
        if not upn or "@" not in upn or not tenant:
            raise AuthenticationError("End-user UPN and tenant are required.")
        return cls(
            upn=upn.lower(),
            tenant_id=tenant.lower(),
            scopes=values("x-hotel-user-scopes"),
            authorized_guest_ids=values("x-hotel-authorized-guest-ids"),
        )


def authorize_end_user(user: EndUser, action_type: str, guest_id: str | None, expected_tenant: str) -> None:
    if not expected_tenant or user.tenant_id != expected_tenant.lower():
        raise AuthorizationError("End user is not in the authorized tenant.")
    if required_scope(action_type) not in user.scopes:
        raise AuthorizationError(f"End user lacks scope {required_scope(action_type)}.")
    if STAFF_SCOPE in user.scopes:
        return
    if guest_id is None or guest_id not in user.authorized_guest_ids:
        raise AuthorizationError("End user is not authorized for this guest record.")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


@dataclass(frozen=True)
class ConfirmationTokens:
    secret: bytes
    ttl_seconds: int = CONFIRMATION_TTL_SECONDS
    clock: Callable[[], float] = time.time

    def __post_init__(self) -> None:
        if len(self.secret) < 32:
            raise ValueError("ACTIONS_CONFIRMATION_SECRET must be at least 32 bytes.")

    def _claims(self, request: Any, user: EndUser) -> dict[str, str]:
        return {
            "h": request.request_hash(),
            "k": str(request.idempotency_key),
            "c": str(request.confirmation_id),
            "t": request.action_type,
            "u": user.upn,
            "tn": user.tenant_id,
        }

    def mint(self, request: Any, user: EndUser) -> tuple[str, int]:
        expires = int(self.clock()) + self.ttl_seconds
        body = _b64(json.dumps({**self._claims(request, user), "exp": expires}, sort_keys=True).encode())
        sig = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}", expires

    def verify(self, token: str | None, request: Any, user: EndUser) -> None:
        if not token or token.count(".") != 1:
            raise AuthorizationError("Explicit confirmation token is required.")
        body, sig = token.split(".")
        expected = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise AuthorizationError("Confirmation token signature is invalid.")
        try:
            claims = json.loads(_unb64(body))
        except ValueError as exc:
            raise AuthorizationError("Confirmation token is malformed.") from exc
        if int(claims.get("exp", 0)) < int(self.clock()):
            raise AuthorizationError("Confirmation token has expired; prepare the action again.")
        for key, value in self._claims(request, user).items():
            if claims.get(key) != value:
                raise AuthorizationError("Confirmation token does not match this request or user.")


def actor_for(caller: str, user: EndUser) -> Actor:
    return Actor(caller_principal=caller, user_upn=user.upn, tenant_id=user.tenant_id,
                 scopes=tuple(sorted(user.scopes)))
