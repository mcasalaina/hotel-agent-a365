"""Exchange the user's Entra token for a Google federated access token (Workload Identity Federation).

Flow: Entra v2 access token (aud = bot app ID) -> sts.googleapis.com token exchange against the
teams-entra pool's OIDC provider -> federated access token for principal://.../subject/<oid>.
Optionally the federated token impersonates a service account (INVOKER_SERVICE_ACCOUNT).
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

from .http import HttpClient

STS_URL = "https://sts.googleapis.com/v1/token"
IAM_CREDENTIALS_URL = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{sa}:generateAccessToken"
CLOUD_PLATFORM = "https://www.googleapis.com/auth/cloud-platform"


@dataclass(frozen=True)
class GoogleToken:
    access_token: str
    expires_at: float

    def valid(self, now: float, margin: float = 60.0) -> bool:
        return self.expires_at - margin > now

    def __repr__(self) -> str:  # never print the token
        return f"GoogleToken(expires_at={self.expires_at:.0f})"


class TokenExchanger:
    def __init__(self, http: HttpClient, sts_audience: str, invoker_service_account: str = "", clock=time.time):
        self._http = http
        self._audience = sts_audience
        self._invoker = invoker_service_account
        self._clock = clock
        # Keyed by a hash of the Entra token, so no token text is kept as a key. Bounded size.
        self._cache: dict[str, GoogleToken] = {}

    async def google_token(self, entra_token: str) -> GoogleToken:
        now = self._clock()
        key = hashlib.sha256(entra_token.encode()).hexdigest()
        cached = self._cache.get(key)
        if cached and cached.valid(now):
            return cached
        token = await self._exchange(entra_token, now)
        if self._invoker:
            token = await self._impersonate(token, now)
        if len(self._cache) > 512:
            self._cache = {k: v for k, v in self._cache.items() if v.valid(now)}
        self._cache[key] = token
        return token

    async def _exchange(self, entra_token: str, now: float) -> GoogleToken:
        response = await self._http.post_form(STS_URL, {
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "audience": self._audience,
            "scope": CLOUD_PLATFORM,
            "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "subject_token": entra_token,
        })
        if response.get("token_type", "").lower() != "bearer" or not response.get("access_token"):
            raise ValueError("STS returned no bearer token")
        return GoogleToken(response["access_token"], now + float(response.get("expires_in", 3600)))

    async def _impersonate(self, federated: GoogleToken, now: float) -> GoogleToken:
        response = await self._http.post_json(
            IAM_CREDENTIALS_URL.format(sa=self._invoker),
            {"scope": [CLOUD_PLATFORM], "lifetime": "3600s"},
            headers={"Authorization": f"Bearer {federated.access_token}"},
        )
        if not response.get("accessToken"):
            raise ValueError("Service account impersonation returned no token")
        # Impersonated tokens can't outlive the federated token that minted them.
        return GoogleToken(response["accessToken"], min(now + 3600, federated.expires_at))
