#!/usr/bin/env bash
# Build and deploy the Teams relay to Cloud Run, then point the Azure Bot at it.
# Needs GCP billing (Cloud Build, Artifact Registry, Secret Manager, Cloud Run) and the
# resources from gcp/infra (sa-relay, Artifact Registry repo, secret, IAM grants).
#
#   RG=<azure resource group> AGENT_ENGINE_ID=<reasoning engine id> gcp/teams_relay/deploy.sh
#
# Steps:
#   1. New bot client secret -> Secret Manager, Azure Bot OAuth connection (gcp/teams/configure_oauth.sh)
#   2. Linux wheels through the approved package feed (no direct PyPI access from the build)
#   3. Cloud Build image -> Artifact Registry
#   4. Cloud Run service: sa-relay identity, secret from Secret Manager, scale to zero, capped instances
#   5. Azure Bot messaging endpoint -> Cloud Run URL; Teams app package
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
source "$HERE/../teams/lib.sh"

RG=${RG:?Set RG to the Azure resource group of the bot}
PROJECT=${PROJECT:-$(config_get project_id)}
REGION=${REGION:-$(config_get region)}
TENANT=${TENANT:-$(config_get teams.tenant_id)}
APP_ID=${APP_ID:-$(config_get teams.bot_app_id)}
AGENT_ENGINE_ID=${AGENT_ENGINE_ID:-$(config_get agent.engine_id)}
SERVICE=${SERVICE:-hotel-teams-relay}
REPO=${REPO:-hotel}
SECRET=${SECRET:-teams-bot-client-secret}
MAX_INSTANCES=${MAX_INSTANCES:-3}
SKIP_OAUTH=${SKIP_OAUTH:-0}
PIP=${PIP:-$GCP_DIR/.venv/bin/pip}
: "${PROJECT:?}" "${REGION:?}" "${TENANT:?}"
: "${APP_ID:?Run gcp/teams/create_bot.sh first}"
: "${AGENT_ENGINE_ID:?Set AGENT_ENGINE_ID or agent.engine_id in gcp/config.json}"

PROJECT_NUMBER=${PROJECT_NUMBER:-$(gcloud projects describe "$PROJECT" --format="value(projectNumber)" --quiet)}
RELAY_SA="sa-relay@$PROJECT.iam.gserviceaccount.com"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$REPO/$SERVICE:$(date -u +%Y%m%d%H%M%S)"

if [ "$SKIP_OAUTH" != "1" ]; then
  echo "== 1. Bot secret and OAuth connection"
  RG="$RG" "$HERE/../teams/configure_oauth.sh"
fi

echo "== 2. Wheels for linux/amd64, Python 3.13"
rm -rf "$HERE/wheels"
"$PIP" download --quiet --dest "$HERE/wheels" --only-binary=:all: \
  --platform manylinux_2_28_x86_64 --platform manylinux2014_x86_64 --platform manylinux_2_17_x86_64 \
  --python-version 3.13 --implementation cp -r "$HERE/requirements.txt"

echo "== 3. Build $IMAGE"
gcloud builds submit "$HERE" --tag="$IMAGE" --region="$REGION" --project="$PROJECT" --quiet

echo "== 4. Deploy Cloud Run service $SERVICE"
# Unauthenticated ingress is required because Azure Bot Service can't attach a Google ID token.
# Every /api/messages request is checked in the app against the Bot Framework JWT (aud = bot app ID).
gcloud run deploy "$SERVICE" \
  --image="$IMAGE" \
  --region="$REGION" \
  --project="$PROJECT" \
  --service-account="$RELAY_SA" \
  --allow-unauthenticated \
  --min-instances=0 \
  --max-instances="$MAX_INSTANCES" \
  --concurrency=40 \
  --cpu=1 --memory=512Mi --timeout=300 \
  --cpu-boost \
  --session-affinity \
  --set-env-vars="GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_PROJECT_NUMBER=$PROJECT_NUMBER,GOOGLE_CLOUD_LOCATION=$REGION,AGENT_ENGINE_ID=$AGENT_ENGINE_ID,ENTRA_TENANT_ID=$TENANT,BOT_APP_ID=$APP_ID,WIF_POOL=teams-entra,WIF_PROVIDER=entra-oidc,OAUTH_CONNECTION_NAME=entra-sso" \
  --set-secrets="BOT_CLIENT_SECRET=$SECRET:latest" \
  --quiet
rm -rf "$HERE/wheels"

URL=$(gcloud run services describe "$SERVICE" --region="$REGION" --project="$PROJECT" \
  --format="value(status.url)" --quiet)
echo "Relay URL: $URL"
curl -fsS "$URL/healthz" && echo

echo "== 5. Azure Bot endpoint and Teams app package"
RG="$RG" "$HERE/../teams/set_endpoint.sh" "$URL"
"$GCP_DIR/.venv/bin/python" "$HERE/../teams/make_teams_app.py" --relay-url "$URL" --output "$HERE/../teams/hotel-gcp-teams-app.zip"
