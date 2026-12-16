"""Build the Teams app package (manifest plus generated icons) for the Databricks guest-services bot."""

import argparse
import json
import zipfile
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw


def png(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-id", required=True, help="Entra app (bot) client ID")
    parser.add_argument("--relay-domain", required=True, help="Container App FQDN of the relay")
    parser.add_argument("--output", type=Path, default=Path("hotel-dbx-teams-app.zip"))
    parser.add_argument("--version", default="1.0.0")
    args = parser.parse_args()
    repo = "https://github.com/mcasalaina/hotel-agent-a365"
    manifest = {
        "$schema": "https://developer.microsoft.com/json-schemas/teams/v1.19/MicrosoftTeams.schema.json",
        "manifestVersion": "1.19",
        "version": args.version,
        "id": args.app_id,
        "developer": {"name": "Hotel demo", "websiteUrl": repo, "privacyUrl": repo, "termsOfUseUrl": repo},
        # name.short is limited to 30 characters.
        "name": {"short": "Hotel Guests (Databricks)", "full": "Hotel Guest Services agent on Databricks"},
        "description": {
            "short": "Hotel guest-services agent served by Databricks Model Serving.",
            "full": "Answers hotel guest-services questions using the Databricks agent endpoint "
                    "hotel-guest-services-agent, signed in as the Teams user.",
        },
        "icons": {"outline": "outline.png", "color": "color.png"},
        "accentColor": "#FF3621",
        # Team scope would require supportsChannelFeatures; the guest bot is a personal chat.
        "bots": [{"botId": args.app_id, "scopes": ["personal"], "isNotificationOnly": False,
                  "supportsCalling": False, "supportsVideo": False, "supportsFiles": False}],
        "permissions": ["identity", "messageTeamMembers"],
        "validDomains": [args.relay_domain, "token.botframework.com"],
    }
    color = Image.new("RGB", (192, 192), (255, 54, 33))
    ImageDraw.Draw(color).rectangle([48, 48, 144, 144], fill="white")
    outline = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    ImageDraw.Draw(outline).rectangle([6, 6, 26, 26], outline="white", width=3)
    with zipfile.ZipFile(args.output, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest, indent=2))
        package.writestr("color.png", png(color))
        package.writestr("outline.png", png(outline))
    print(args.output)


if __name__ == "__main__":
    main()
