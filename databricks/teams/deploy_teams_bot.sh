#!/usr/bin/env bash
# Deploy the Teams relay for the Databricks guest-services agent.
#
# Teams -> Azure Bot Service -> relay (Azure Container Apps) -> Databricks Model Serving endpoint.
# The relay is the Databricks Teams bot sample (Public Preview pattern in the Databricks docs).
# The signed-in Teams user's Entra token is exchanged for a Databricks token through an account
# OAuth federation policy, so the endpoint is called as that user (users need CAN_QUERY).
#
# Prerequisites: az CLI signed in as subscription Owner and Databricks account admin, git, python3
# with Pillow, and an approved Python package feed in PIP_INDEX_URL.
set -euo pipefail

RG=${RG:-rg-mcasalainas-4iqs-zmansoor}
TENANT=${TENANT:-$(az account show --query tenantId -o tsv)}
ACR=${ACR:-hotelagentzmansooracr}
ENVIRONMENT=${ENVIRONMENT:-hotel-agent-private-recovery-env}
RELAY=${RELAY:-hotel-dbx-teams-relay}
BOT=${BOT:-hotel-dbx-guest-services-bot}
APP_NAME=${APP_NAME:-"Hotel Guest Services Databricks Bot"}
CONNECTION=${CONNECTION:-databricks-oauth}
DATABRICKS_HOST=${DATABRICKS_HOST:?Set DATABRICKS_HOST to the workspace URL}
DATABRICKS_ACCOUNT_ID=${DATABRICKS_ACCOUNT_ID:?Set DATABRICKS_ACCOUNT_ID}
ENDPOINT=${ENDPOINT:-hotel-guest-services-agent}
SAMPLE_REPO=https://github.com/databricks-solutions/teams-databricks-bot-service
SAMPLE_COMMIT=136b7fb6b6672a436beb6d5f663f712d21b9624d
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${WORK:-$(mktemp -d)}

echo "1. Entra app for the bot and its user sign-in"
APP_ID=$(az ad app list --display-name "$APP_NAME" --query "[0].appId" -o tsv)
if [ -z "$APP_ID" ]; then
  APP_ID=$(az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg \
    --web-redirect-uris https://token.botframework.com/.auth/web/redirect --query appId -o tsv)
  SCOPE_ID=$(python3 -c "import uuid;print(uuid.uuid4())")
  az ad app update --id "$APP_ID" --identifier-uris "api://$APP_ID" \
    --set api="{\"requestedAccessTokenVersion\":2,\"oauth2PermissionScopes\":[{\"id\":\"$SCOPE_ID\",\"value\":\"access_as_user\",\"type\":\"User\",\"isEnabled\":true,\"adminConsentDisplayName\":\"Access the hotel agent as the user\",\"adminConsentDescription\":\"Lets the Teams bot call the hotel agent as the signed-in user.\",\"userConsentDisplayName\":\"Access the hotel agent as you\",\"userConsentDescription\":\"Lets the Teams bot call the hotel agent as you.\"}]}" \
    --optional-claims '{"accessToken":[{"name":"preferred_username","essential":false}]}'
  az ad sp create --id "$APP_ID" -o none
  # openid, profile, email on Microsoft Graph, consented for the tenant.
  az ad app permission add --id "$APP_ID" --api 00000003-0000-0000-c000-000000000000 \
    --api-permissions 37f7f235-527c-4136-accd-4a02d197296e=Scope 14dad69e-099b-42c9-810b-d002981feec1=Scope 64a6cdd6-aab1-4aaf-94b8-3cc8405e90d0=Scope
  az ad app permission admin-consent --id "$APP_ID"
fi
BOT_SECRET=$(az ad app credential reset --id "$APP_ID" --display-name dbx-teams-bot --append --years 1 --query password -o tsv)

echo "2. Account OAuth federation policy (Entra user token -> Databricks token)"
DBX_TOKEN=$(az account get-access-token --resource 2ff814a6-3304-4ab8-85cb-cd0e6f879c1d --query accessToken -o tsv)
curl -sf -X POST -H "Authorization: Bearer $DBX_TOKEN" -H "Content-Type: application/json" \
  "https://accounts.azuredatabricks.net/api/2.0/accounts/$DATABRICKS_ACCOUNT_ID/federationPolicies?policy_id=hotel-teams-bot" \
  -d "{\"description\":\"Teams bot Entra token exchange for hotel guest-services agent\",\"oidc_policy\":{\"issuer\":\"https://login.microsoftonline.com/$TENANT/v2.0\",\"audiences\":[\"$APP_ID\"],\"subject_claim\":\"preferred_username\"}}" \
  >/dev/null || echo "   federation policy already exists"

echo "3. Relay image: pinned sample + guest-facing patch, offline install from prebuilt wheels"
git clone -q "$SAMPLE_REPO" "$WORK/teams" && git -C "$WORK/teams" checkout -q "$SAMPLE_COMMIT"
python3 "$HERE/patch_bot.py" "$WORK/teams/teams-bot"
cp "$HERE/Dockerfile" "$HERE/constraints.txt" "$WORK/teams/"
# Resolve Linux CPython 3.13 wheels through the configured feed so the image build stays offline.
python3 -m pip download -q --dest "$WORK/teams/wheels" --only-binary=:all: \
  --platform manylinux2014_x86_64 --platform manylinux_2_28_x86_64 --python-version 3.13 \
  -r "$WORK/teams/teams-bot/requirements.txt" -c "$WORK/teams/constraints.txt" || true
# A few dependencies publish only sdists; build them as pure-Python wheels.
for pkg in emoji==1.7.0 aiounittest==1.3.0 grapheme==0.5; do
  python3 -m pip wheel -q --no-deps --wheel-dir "$WORK/teams/wheels" "$pkg"
done
rm -rf "$WORK/teams/.git"
TAG=hotel-dbx-teams-bot:${SAMPLE_COMMIT:0:7}
az acr build -r "$ACR" -t "$TAG" --no-logs "$WORK/teams" -o none

echo "4. Container App relay"
az containerapp create -g "$RG" -n "$RELAY" --environment "$ENVIRONMENT" \
  --image "$ACR.azurecr.io/$TAG" --registry-server "$ACR.azurecr.io" --registry-identity system --system-assigned \
  --ingress external --target-port 8000 --min-replicas 1 --max-replicas 1 --cpu 0.5 --memory 1Gi \
  --secrets bot-password="$BOT_SECRET" \
  --env-vars MicrosoftAppId="$APP_ID" MicrosoftAppPassword=secretref:bot-password MicrosoftAppType=SingleTenant \
    MicrosoftTenantId="$TENANT" ConnectionName="$CONNECTION" DATABRICKS_HOST="$DATABRICKS_HOST" \
    SERVING_ENDPOINT_NAME="$ENDPOINT" SHOW_TOOL_CARDS=false -o none
FQDN=$(az containerapp show -g "$RG" -n "$RELAY" --query properties.configuration.ingress.fqdn -o tsv)

echo "5. Azure Bot, Teams channel and OAuth connection"
az bot create -g "$RG" -n "$BOT" --app-type SingleTenant --appid "$APP_ID" --tenant-id "$TENANT" \
  --sku F0 --location global --endpoint "https://$FQDN/api/messages" -o none
az bot msteams create -g "$RG" -n "$BOT" -o none
az bot authsetting create -g "$RG" -n "$BOT" -c "$CONNECTION" --client-id "$APP_ID" --client-secret "$BOT_SECRET" \
  --service Aadv2 --provider-scope-string "api://$APP_ID/access_as_user" --parameters tenantId="$TENANT" -o none

echo "6. Endpoint access for workspace users"
ENDPOINT_ID=$(curl -sf -H "Authorization: Bearer $DBX_TOKEN" "$DATABRICKS_HOST/api/2.0/serving-endpoints/$ENDPOINT" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
curl -sf -X PATCH -H "Authorization: Bearer $DBX_TOKEN" -H "Content-Type: application/json" \
  "$DATABRICKS_HOST/api/2.0/permissions/serving-endpoints/$ENDPOINT_ID" \
  -d '{"access_control_list":[{"group_name":"users","permission_level":"CAN_QUERY"}]}' >/dev/null

echo "7. Teams app package"
python3 "$HERE/make_teams_app.py" --app-id "$APP_ID" --relay-domain "$FQDN" --output "$WORK/hotel-dbx-teams-app.zip"
cat <<EOF
Upload $WORK/hotel-dbx-teams-app.zip in Teams (Apps > Manage your apps > Upload an app), or publish it
to the org catalog with a Graph token that has AppCatalog.ReadWrite.All:
  POST https://graph.microsoft.com/v1.0/appCatalogs/teamsApps  (Content-Type: application/zip)
The az CLI Graph token doesn't carry that scope; use a device-code sign-in with a client that does.
EOF
