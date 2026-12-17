"""aiohttp entry point for Cloud Run: POST /api/messages (Bot Framework JWT required), GET /healthz."""

from __future__ import annotations

import logging
import os
import warnings

from aiohttp import web
from microsoft_agents.hosting.aiohttp import jwt_authorization_decorator, start_agent_process

from .bot import create_app_components

logger = logging.getLogger(__name__)
AGENT_CONFIGURATION = "agent_configuration"  # key the SDK's JWT check reads from the aiohttp app
# The SDK requires a plain string app key, which aiohttp warns about.
warnings.filterwarnings("ignore", category=web.NotAppKeyWarning, module=__name__)


def build_web_app(env=os.environ) -> web.Application:
    _settings, agent_app, adapter, sdk_config, http = create_app_components(env)

    @jwt_authorization_decorator
    async def authorized_messages(request: web.Request) -> web.StreamResponse:
        request["jwt_checked"] = True
        response = await start_agent_process(request, agent_app, adapter)
        return response or web.Response(status=202)

    async def messages(request: web.Request) -> web.StreamResponse:
        try:
            return await authorized_messages(request)
        except Exception as exc:
            if request.get("jwt_checked"):
                raise
            # The SDK raises (instead of answering 401) for some malformed tokens, e.g. no `kid`.
            logger.warning("Rejected Bot Framework token: %s", type(exc).__name__)
            return web.json_response({"error": "Invalid token or authentication failed."}, status=401)

    async def healthz(_request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def close_http(_app: web.Application) -> None:
        await http.close()

    app = web.Application()
    # The JWT validator reads the bot's app ID and tenant from here to check Bot Framework tokens.
    app[AGENT_CONFIGURATION] = sdk_config
    app.router.add_post("/api/messages", messages)
    app.router.add_get("/healthz", healthz)
    app.on_cleanup.append(close_http)
    return app


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(levelname)s %(name)s %(message)s")
    # The SDK logs activity payloads at DEBUG; keep it quiet so prompts never reach the logs.
    logging.getLogger("microsoft_agents").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    web.run_app(build_web_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
