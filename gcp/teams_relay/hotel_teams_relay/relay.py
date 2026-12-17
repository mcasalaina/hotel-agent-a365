"""Channel-independent relay logic: user token -> Google token -> Agent Engine session -> answer."""

from __future__ import annotations

import logging
from collections import OrderedDict

from .agent_engine import AgentEngineClient
from .google_sts import TokenExchanger
from .http import HttpError
from .identity import EntraUser, IdentityError, user_from_token
from .settings import RelaySettings

logger = logging.getLogger(__name__)

UNAVAILABLE = "I could not complete that request because the hotel service is unavailable. Please try again."
NO_ACCESS = ("Your account isn't allowed to use the hotel agent yet. Ask the administrator to grant "
             "your Microsoft Entra account access in Google Cloud.")
SIGN_IN_AGAIN = "Your sign-in couldn't be used. Type `signout`, then send your question again to sign in."
RESET_DONE = "Started a new conversation."


class SessionMap:
    """Bounded in-memory map of (user oid, Teams conversation) -> Agent Engine session ID.

    Losing it (scale to zero, another instance) is harmless: the session is found again by listing
    the user's sessions and matching the conversation ID stored in session state.
    """

    def __init__(self, max_entries: int = 5000):
        self._items: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._max = max_entries

    def get(self, oid: str, conversation_id: str) -> str | None:
        key = (oid, conversation_id)
        if key in self._items:
            self._items.move_to_end(key)
        return self._items.get(key)

    def set(self, oid: str, conversation_id: str, session_id: str) -> None:
        self._items[(oid, conversation_id)] = session_id
        self._items.move_to_end((oid, conversation_id))
        while len(self._items) > self._max:
            self._items.popitem(last=False)

    def drop(self, oid: str, conversation_id: str) -> None:
        self._items.pop((oid, conversation_id), None)


class GuestRelay:
    def __init__(self, settings: RelaySettings, exchanger: TokenExchanger, agent: AgentEngineClient,
                 sessions: SessionMap | None = None):
        self._settings = settings
        self._exchanger = exchanger
        self._agent = agent
        self._sessions = sessions or SessionMap()

    def _user(self, entra_token: str) -> EntraUser:
        return user_from_token(entra_token, tenant_id=self._settings.tenant_id, audience=self._settings.bot_app_id)

    async def _session(self, token: str, user: EntraUser, conversation_id: str, fresh: bool = False) -> str:
        if not fresh:
            session_id = self._sessions.get(user.oid, conversation_id)
            if session_id:
                return session_id
            session_id = await self._agent.find_session(token, user.oid, conversation_id)
            if session_id:
                self._sessions.set(user.oid, conversation_id, session_id)
                return session_id
        state = user.session_state(self._settings.principal_prefix + user.oid, conversation_id)
        session_id = await self._agent.create_session(token, user.oid, state)
        self._sessions.set(user.oid, conversation_id, session_id)
        return session_id

    async def answer(self, entra_token: str, conversation_id: str, text: str) -> str:
        try:
            user = self._user(entra_token)
            google = await self._exchanger.google_token(entra_token)
            session_id = await self._session(google.access_token, user, conversation_id)
            try:
                return await self._agent.ask(google.access_token, user.oid, session_id, text)
            except HttpError as exc:
                if exc.status != 404:
                    raise
                # The session expired or was deleted: start a new one once.
                self._sessions.drop(user.oid, conversation_id)
                session_id = await self._session(google.access_token, user, conversation_id, fresh=True)
                return await self._agent.ask(google.access_token, user.oid, session_id, text)
        except IdentityError as exc:
            logger.warning("Rejected user token: %s", exc)
            return SIGN_IN_AGAIN
        except HttpError as exc:
            logger.warning("Upstream call failed with HTTP %s", exc.status)
            return NO_ACCESS if exc.status in (401, 403) else UNAVAILABLE
        except Exception as exc:  # noqa: BLE001 - the guest gets a safe message; details stay in logs
            logger.error("Relay turn failed: %s", type(exc).__name__)
            return UNAVAILABLE

    async def reset(self, entra_token: str, conversation_id: str) -> str:
        try:
            user = self._user(entra_token)
            google = await self._exchanger.google_token(entra_token)
            await self._session(google.access_token, user, conversation_id, fresh=True)
            return RESET_DONE
        except IdentityError:
            return SIGN_IN_AGAIN
        except HttpError as exc:
            logger.warning("Reset failed with HTTP %s", exc.status)
            return NO_ACCESS if exc.status in (401, 403) else UNAVAILABLE
