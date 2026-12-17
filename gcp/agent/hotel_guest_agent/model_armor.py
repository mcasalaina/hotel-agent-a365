"""Model Armor hook point (before_model_callback), enabled by HOTEL_MODEL_ARMOR_ENABLED.

Calls `sanitizeUserPrompt` on the regional endpoint
https://modelarmor.{LOCATION}.rep.googleapis.com/v1/projects/P/locations/L/templates/T:sanitizeUserPrompt
and blocks the model call when `sanitizationResult.filterMatchState` is MATCH_FOUND
(https://docs.cloud.google.com/model-armor/sanitize-prompts-responses).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

BLOCKED_MESSAGE = "I can't help with that request."
Sanitizer = Callable[[str], dict[str, Any]]


def rest_sanitizer(project: str, location: str, template: str) -> Sanitizer:
    url = (
        f"https://modelarmor.{location}.rep.googleapis.com/v1/projects/{project}/locations/{location}"
        f"/templates/{template}:sanitizeUserPrompt"
    )

    def sanitize(text: str) -> dict[str, Any]:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        response = AuthorizedSession(credentials).post(url, json={"userPromptData": {"text": text}}, timeout=30)
        response.raise_for_status()
        return response.json()

    return sanitize


def _last_user_text(llm_request: Any) -> str:
    # Only the newest user message is screened; later model calls in the same turn end with
    # function responses and need no re-screening.
    contents = getattr(llm_request, "contents", None) or []
    if not contents or getattr(contents[-1], "role", None) != "user":
        return ""
    parts = [getattr(p, "text", None) for p in (contents[-1].parts or [])]
    return "\n".join(p for p in parts if p)


def make_model_armor_callback(sanitizer: Sanitizer, fail_closed: bool = True):
    def before_model(callback_context: Any, llm_request: Any) -> Any:
        text = _last_user_text(llm_request)
        if not text:
            return None
        try:
            verdict = sanitizer(text)
            blocked = (verdict.get("sanitizationResult") or {}).get("filterMatchState") == "MATCH_FOUND"
        except Exception:
            blocked = fail_closed
        if not blocked:
            return None
        from google.adk.models import LlmResponse
        from google.genai import types

        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=BLOCKED_MESSAGE)]))

    return before_model
