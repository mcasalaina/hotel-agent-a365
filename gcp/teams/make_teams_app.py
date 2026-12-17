"""Build the Teams app package (manifest plus generated icons) for the Google Cloud hotel bot.

The package enables Teams SSO (webApplicationInfo -> api://botid-<appId>), so the relay receives
the user's Entra token without a sign-in card in most cases. Upload the zip in Teams on the web:
Apps > Manage your apps > Upload an app > Upload a custom app.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image, ImageDraw

REPO = "https://github.com/mcasalaina/hotel-agent-a365"
CONFIG = Path(__file__).resolve().parent.parent / "config.json"


def png(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def icons() -> tuple[bytes, bytes]:
    color = Image.new("RGB", (192, 192), (66, 133, 244))
    draw = ImageDraw.Draw(color)
    draw.rectangle([48, 48, 144, 144], fill="white")
    draw.rectangle([72, 72, 120, 120], fill=(66, 133, 244))
    outline = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    ImageDraw.Draw(outline).rectangle([6, 6, 26, 26], outline="white", width=3)
    return png(color), png(outline)


def build_manifest(app_id: str, relay_domain: str | None, version: str) -> dict:
    domains = ["token.botframework.com"]
    if relay_domain:
        domains.insert(0, relay_domain)
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/teams/v1.19/MicrosoftTeams.schema.json",
        "manifestVersion": "1.19",
        "version": version,
        "id": app_id,
        "developer": {"name": "Hotel demo", "websiteUrl": REPO, "privacyUrl": REPO, "termsOfUseUrl": REPO},
        # name.short is limited to 30 characters.
        "name": {"short": "Hotel Guests (Google Cloud)", "full": "Hotel Guest Services agent on Google Cloud"},
        "description": {
            "short": "Hotel guest-services agent on Google Cloud Agent Engine.",
            "full": "Answers hotel guest-services questions with the ADK agent on Vertex AI Agent Engine, "
                    "called as the signed-in Teams user through Workload Identity Federation.",
        },
        "icons": {"outline": "outline.png", "color": "color.png"},
        "accentColor": "#4285F4",
        # Team scope would need supportsChannelFeatures; the guest bot is a personal chat.
        "bots": [{"botId": app_id, "scopes": ["personal"], "isNotificationOnly": False,
                  "supportsCalling": False, "supportsVideo": False, "supportsFiles": False}],
        "permissions": ["identity", "messageTeamMembers"],
        "validDomains": domains,
        "webApplicationInfo": {"id": app_id, "resource": f"api://botid-{app_id}"},
    }


def write_package(manifest: dict, output: Path) -> Path:
    color, outline = icons()
    with zipfile.ZipFile(output, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest, indent=2))
        package.writestr("color.png", color)
        package.writestr("outline.png", outline)
    return output


def main(argv: list[str] | None = None) -> None:
    config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    teams = config.get("teams", {})
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app-id", default=teams.get("bot_app_id") or None, help="Bot Entra app (client) ID")
    parser.add_argument("--relay-url", default=teams.get("relay_url") or None, help="Cloud Run relay URL")
    parser.add_argument("--output", type=Path, default=Path("hotel-gcp-teams-app.zip"))
    parser.add_argument("--version", default="1.0.0")
    args = parser.parse_args(argv)
    if not args.app_id:
        parser.error("--app-id is required (or set teams.bot_app_id in gcp/config.json)")
    domain = urlparse(args.relay_url).hostname if args.relay_url else None
    print(write_package(build_manifest(args.app_id, domain, args.version), args.output))


if __name__ == "__main__":
    main(sys.argv[1:])
