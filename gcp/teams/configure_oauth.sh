#!/usr/bin/env bash
# Create the bot client secret, store it in Secret Manager, and (re)create the Azure Bot OAuth
# connection that Teams SSO uses. Called by gcp/teams_relay/deploy.sh; needs GCP billing because
# Secret Manager is a billed API.
#
# The secret only travels through pipes and the az authsetting call: it is never echoed, logged,
# or written to disk. Older client secrets of the app are left in place; prune them with
# `az ad app credential delete` once the new version is live.
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/lib.sh"

RG=${RG:?Set RG to the Azure resource group of the bot}
BOT=${BOT:-$(config_get teams.bot_name)}
BOT=${BOT:-hotel-gcp-guest-services-bot}
APP_ID=${APP_ID:-$(config_get teams.bot_app_id)}
TENANT=${TENANT:-$(config_get teams.tenant_id)}
PROJECT=${PROJECT:-$(config_get project_id)}
SECRET=${SECRET:-teams-bot-client-secret}
CONNECTION=${CONNECTION:-entra-sso}
: "${APP_ID:?Run create_bot.sh first}"

echo "1. New client secret -> Secret Manager $SECRET"
if ! gcloud secrets describe "$SECRET" --project="$PROJECT" --format="value(name)" --quiet >/dev/null 2>&1; then
  gcloud secrets create "$SECRET" --project="$PROJECT" --replication-policy=automatic --quiet
fi
BOT_SECRET=$(az ad app credential reset --id "$APP_ID" --display-name gcp-teams-relay --append --years 1 --query password -o tsv)
printf '%s' "$BOT_SECRET" | gcloud secrets versions add "$SECRET" --project="$PROJECT" --data-file=- --quiet

echo "2. Azure Bot OAuth connection $CONNECTION (Entra v2, SSO token exchange)"
az bot authsetting delete -g "$RG" -n "$BOT" -c "$CONNECTION" -o none 2>/dev/null || true
az bot authsetting create -g "$RG" -n "$BOT" -c "$CONNECTION" --service Aadv2 \
  --client-id "$APP_ID" --client-secret "$BOT_SECRET" \
  --provider-scope-string "api://botid-$APP_ID/access_as_user" \
  --parameters tenantId="$TENANT" tokenExchangeUrl="api://botid-$APP_ID" -o none
unset BOT_SECRET
config_set teams.oauth_connection "$CONNECTION"
echo "Done."
