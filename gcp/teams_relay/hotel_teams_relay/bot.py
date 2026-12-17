"""Microsoft 365 Agents SDK wiring for the Teams bot: routes, SSO handler and typing indicator."""

from __future__ import annotations

import logging
import os
import re
from typing import Mapping

from microsoft_agents.activity import load_configuration_from_env
from microsoft_agents.authentication.msal import MsalConnectionManager
from microsoft_agents.hosting.aiohttp import CloudAdapter
from microsoft_agents.hosting.core import (
    AgentApplication,
    ApplicationOptions,
    Authorization,
    MemoryStorage,
    TurnContext,
    TurnState,
)
from microsoft_agents.hosting.core.app.oauth import AuthHandlerConfig

from .agent_engine import AgentEngineClient
from .google_sts import TokenExchanger
from .http import AiohttpClient
from .relay import UNAVAILABLE, GuestRelay
from .settings import RelaySettings

logger = logging.getLogger(__name__)

WELCOME = ("Hi! I'm the hotel guest-services assistant on Google Cloud. Ask about amenities, "
           "policies, or your reservation. Type `reset` to start over or `signout` to sign out.")
RESET_WORDS = {"reset", "/reset", "new conversation"}
# The SDK fully matches message routes against the text (after the bot mention is removed).
SIGNOUT_PATTERN = re.compile(r"\s*/?(sign\s?out|log\s?out)\s*", re.IGNORECASE)


def sdk_environment(settings: RelaySettings, env: Mapping[str, str]) -> dict:
    """Map the relay settings onto the Agents SDK configuration names.

    The bot client secret arrives from Secret Manager as BOT_CLIENT_SECRET.
    """
    prefix = "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__"
    config = {
        prefix + "AUTHTYPE": "ClientSecret",
        prefix + "CLIENTID": settings.bot_app_id,
        prefix + "TENANTID": settings.tenant_id,
        prefix + "CLIENTSECRET": env.get("BOT_CLIENT_SECRET", ""),
        "CONNECTIONSMAP__0__SERVICEURL": "*",
        "CONNECTIONSMAP__0__CONNECTION": "SERVICE_CONNECTION",
    }
    return config


def create_app_components(env: Mapping[str, str] = os.environ):
    settings = RelaySettings.from_env(env)
    sdk_config = load_configuration_from_env(sdk_environment(settings, env))
    storage = MemoryStorage()
    connections = MsalConnectionManager(config=sdk_config)
    adapter = CloudAdapter(connection_manager=connections)
    authorization = Authorization(
        storage,
        connections,
        auth_handlers={
            settings.auth_handler: AuthHandlerConfig(
                name=settings.auth_handler,
                title="Sign in to the hotel agent",
                text="Sign in with your work account",
                abs_oauth_connection_name=env.get("OAUTH_CONNECTION_NAME", "entra-sso"),
                auth_type="UserAuthorization",
            )
        },
        auto_sign_in=False,
    )
    agent_app = AgentApplication[TurnState](
        ApplicationOptions(storage=storage, start_typing_timer=True,
                           remove_recipient_mention=True),
        authorization=authorization,
    )

    http = AiohttpClient(timeout_seconds=settings.agent_timeout_seconds)
    relay = GuestRelay(
        settings,
        TokenExchanger(http, settings.sts_audience, settings.invoker_service_account),
        AgentEngineClient(http, settings.agent_engine_url, settings.project_id),
    )
    register_routes(agent_app, relay, settings.auth_handler)
    return settings, agent_app, adapter, sdk_config, http


def register_routes(app: AgentApplication, relay: GuestRelay, handler: str) -> None:
    @app.conversation_update("membersAdded")
    async def on_members_added(context: TurnContext, _state: TurnState):
        for member in context.activity.members_added or []:
            if member.id != context.activity.recipient.id:
                await context.send_activity(WELCOME)

    @app.message(SIGNOUT_PATTERN)
    async def on_sign_out(context: TurnContext, _state: TurnState):
        await app.auth.sign_out(context, handler)
        await context.send_activity("You're signed out.")

    @app.message(auth_handlers=[handler])
    async def on_message(context: TurnContext, _state: TurnState):
        text = (context.activity.text or "").strip()
        if not text:
            await context.send_activity("Please type your question.")
            return
        token_response = await app.auth.get_token(context, handler)
        if not token_response or not token_response.token:
            await context.send_activity(UNAVAILABLE)
            return
        conversation_id = context.activity.conversation.id
        if text.lower() in RESET_WORDS:
            reply = await relay.reset(token_response.token, conversation_id)
        else:
            reply = await relay.answer(token_response.token, conversation_id, text)
        await context.send_activity(reply)

    @app.error
    async def on_error(context: TurnContext, error: Exception):
        # Log the type only: exception text can contain request data.
        logger.error("Unhandled turn error: %s", type(error).__name__)
        await context.send_activity(UNAVAILABLE)
