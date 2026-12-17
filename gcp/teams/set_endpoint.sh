#!/usr/bin/env bash
# Point the Azure Bot at the Cloud Run relay. Run after gcp/teams_relay/deploy.sh.
#   RG=<resource group> ./set_endpoint.sh [https://hotel-teams-relay-xxxx.us-east4.run.app]
# Without an argument the URL is read from Cloud Run. Only the bot's endpoint changes.
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/lib.sh"

RG=${RG:?Set RG to the Azure resource group of the bot}
BOT=${BOT:-$(config_get teams.bot_name)}
BOT=${BOT:-hotel-gcp-guest-services-bot}
PROJECT=${PROJECT:-$(config_get project_id)}
REGION=${REGION:-$(config_get region)}
SERVICE=${SERVICE:-hotel-teams-relay}

URL=${1:-}
if [ -z "$URL" ]; then
  URL=$(gcloud run services describe "$SERVICE" --region="$REGION" --project="$PROJECT" \
    --format="value(status.url)" --quiet)
fi
case "$URL" in
  https://*) ;;
  *) echo "Relay URL must start with https:// (got '$URL')" >&2; exit 1 ;;
esac
ENDPOINT="${URL%/}/api/messages"

az bot update -g "$RG" -n "$BOT" --endpoint "$ENDPOINT" -o none
echo "Messaging endpoint: $(az bot show -g "$RG" -n "$BOT" --query properties.endpoint -o tsv)"
config_set teams.relay_url "${URL%/}"
