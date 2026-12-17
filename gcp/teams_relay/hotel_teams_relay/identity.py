"""Entra user identity taken from the token the Bot Service OAuth connection returns.

The token's signature is verified by Google STS during the exchange. These local checks only fail
fast with a clear reason and pick the identity fields that go into the agent session state.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import jwt


class IdentityError(Exception):
    """The user token can't be used for this tenant and bot."""


@dataclass(frozen=True)
class EntraUser:
    oid: str
    tenant_id: str
    upn: str
    name: str

    def session_state(self, principal: str, conversation_id: str) -> dict:
        # Identity and authorization context for the ADK agent. No tokens.
        return {
            "user_oid": self.oid,
            "user_upn": self.upn,
            "user_name": self.name,
            "tenant_id": self.tenant_id,
            "auth_principal": principal,
            "auth_method": "entra-wif",
            "channel": "msteams",
            "teams_conversation_id": conversation_id,
        }


def user_from_token(token: str, *, tenant_id: str, audience: str, now: float | None = None) -> EntraUser:
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise IdentityError("user token is not a JWT") from exc
    if claims.get("tid") != tenant_id:
        raise IdentityError("user token is from another tenant")
    if claims.get("iss") != f"https://login.microsoftonline.com/{tenant_id}/v2.0":
        raise IdentityError("user token is not an Entra v2 token")
    if claims.get("aud") != audience:
        raise IdentityError("user token audience is not the bot app")
    if float(claims.get("exp", 0)) <= (now if now is not None else time.time()) + 30:
        raise IdentityError("user token is expired")
    oid = claims.get("oid")
    if not oid:
        raise IdentityError("user token has no oid")
    upn = claims.get("preferred_username") or claims.get("upn") or claims.get("email") or ""
    return EntraUser(oid=oid, tenant_id=tenant_id, upn=upn, name=claims.get("name", ""))
