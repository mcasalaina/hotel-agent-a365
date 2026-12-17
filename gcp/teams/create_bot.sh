#!/usr/bin/env bash
# Create (or reconcile) the Azure side of the Google Cloud hotel Teams bot. Azure is only the
# Teams channel proxy: an Entra app plus an Azure Bot registration. There is no Azure compute.
#
#   Teams -> Azure Bot Service (hotel-gcp-guest-services-bot) -> Cloud Run hotel-teams-relay
#         -> Google STS (WIF pool teams-entra) -> Agent Engine ADK agent
#
# Idempotent: rerun it at any time. It never creates a client secret (gcp/teams_relay/deploy.sh
# creates one and stores it in Secret Manager) and never sets a messaging endpoint
# (set_endpoint.sh does that once the Cloud Run URL exists). It records the app ID in
# gcp/config.json (gitignored).
#
# Prerequisites: az CLI signed in to the bot tenant with rights to create app registrations, grant
# tenant-wide admin consent, and create resources in $RG; python3.
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/lib.sh"

RG=${RG:?Set RG to the Azure resource group for the bot registration}
TENANT=${TENANT:-$(config_get teams.tenant_id)}
TENANT=${TENANT:-$(az account show --query tenantId -o tsv)}
BOT=${BOT:-hotel-gcp-guest-services-bot}
APP_NAME=${APP_NAME:-"Hotel Guest Services GCP Bot"}
GRAPH=00000003-0000-0000-c000-000000000000
# Microsoft Graph delegated permissions: openid, profile, email.
GRAPH_SCOPES="37f7f235-527c-4136-accd-4a02d197296e 14dad69e-099b-42c9-810b-d002981feec1 64a6cdd6-aab1-4aaf-94b8-3cc8405e90d0"
# Teams desktop/mobile and Teams web clients, pre-authorized so SSO is silent.
TEAMS_CLIENTS="1fec8e78-bce4-4aaf-ab1b-5451cc387264 5e3ce6c0-2b1f-4285-8d4b-75ee78787346"

if [ "$(az account show --query tenantId -o tsv)" != "$TENANT" ]; then
  echo "az CLI is signed in to a different tenant than the configured one" >&2
  exit 1
fi

echo "1. Entra app registration: $APP_NAME"
APP_ID=$(az ad app list --display-name "$APP_NAME" --query "[0].appId" -o tsv)
if [ -z "$APP_ID" ]; then
  APP_ID=$(az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg \
    --web-redirect-uris https://token.botframework.com/.auth/web/redirect --query appId -o tsv)
  echo "   created $APP_ID"
else
  echo "   exists $APP_ID"
fi
config_set teams.bot_app_id "$APP_ID"

echo "2. Exposed API access_as_user (v2 access tokens, Teams clients pre-authorized)"
# Reuse the scope ID on reruns; Entra rejects changing the ID of an enabled scope.
SCOPE_ID=$(az ad app show --id "$APP_ID" --query "api.oauth2PermissionScopes[?value=='access_as_user'].id | [0]" -o tsv)
SCOPE_ID=${SCOPE_ID:-$(python3 -c "import uuid;print(uuid.uuid4())")}
API=$(python3 - "$SCOPE_ID" $TEAMS_CLIENTS <<'PY'
import json, sys
scope, clients = sys.argv[1], sys.argv[2:]
print(json.dumps({
    "requestedAccessTokenVersion": 2,
    "oauth2PermissionScopes": [{
        "id": scope, "value": "access_as_user", "type": "User", "isEnabled": True,
        "adminConsentDisplayName": "Access the hotel agent as the user",
        "adminConsentDescription": "Lets the Teams bot call the Google Cloud hotel agent as the signed-in user.",
        "userConsentDisplayName": "Access the hotel agent as you",
        "userConsentDescription": "Lets the Teams bot call the hotel agent as you.",
    }],
    "preAuthorizedApplications": [{"appId": c, "delegatedPermissionIds": [scope]} for c in clients],
}))
PY
)
# The scope must exist before it can be pre-authorized, so set the scope first, then the full API.
az ad app update --id "$APP_ID" --identifier-uris "api://botid-$APP_ID" "api://$APP_ID" \
  --set api="$(python3 -c 'import json,sys;a=json.loads(sys.argv[1]);a["preAuthorizedApplications"]=[];print(json.dumps(a))' "$API")" \
  --optional-claims '{"accessToken":[{"name":"preferred_username","essential":false},{"name":"upn","essential":false},{"name":"email","essential":false}]}'
az ad app update --id "$APP_ID" --set api="$API"

echo "3. Service principal and Graph openid/profile/email with admin consent"
az ad sp show --id "$APP_ID" --query id -o tsv >/dev/null 2>&1 || az ad sp create --id "$APP_ID" -o none
HAVE=$(az ad app show --id "$APP_ID" --query "requiredResourceAccess[?resourceAppId=='$GRAPH'].resourceAccess[].id" -o tsv)
for scope in $GRAPH_SCOPES; do
  case "$HAVE" in
    *"$scope"*) ;;
    *) az ad app permission add --id "$APP_ID" --api "$GRAPH" --api-permissions "$scope=Scope" -o none 2>/dev/null ;;
  esac
done
# Admin consent can fail, or grant only some scopes, for a while after the service principal and
# permissions are created, so retry until the tenant-wide grant has all three scopes.
SP_ID=$(az ad sp show --id "$APP_ID" --query id -o tsv)
for attempt in 1 2 3 4 5 6; do
  az ad app permission admin-consent --id "$APP_ID" 2>/dev/null || true
  GRANTED=$(az rest --method get \
    --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?\$filter=clientId eq '$SP_ID' and consentType eq 'AllPrincipals'" \
    --query "value[].scope" -o tsv 2>/dev/null || true)
  MISSING=0
  for want in openid profile email; do
    case " $GRANTED " in *" $want "*) ;; *) MISSING=1 ;; esac
  done
  [ "$MISSING" = 0 ] && break
  [ "$attempt" = 6 ] && { echo "admin consent incomplete (granted: $GRANTED)" >&2; exit 1; }
  sleep 10
done

echo "4. Azure Bot $BOT (F0, global, SingleTenant, no messaging endpoint yet)"
if az bot show -g "$RG" -n "$BOT" --query name -o tsv >/dev/null 2>&1; then
  echo "   exists"
else
  az bot create -g "$RG" -n "$BOT" --app-type SingleTenant --appid "$APP_ID" --tenant-id "$TENANT" \
    --sku F0 --location global --display-name "Hotel Guest Services (Google Cloud)" \
    --description "Teams channel proxy for the Google Cloud hotel guest-services agent. The messaging endpoint is the Cloud Run relay." \
    -o none
fi
config_set teams.bot_name "$BOT"

echo "5. Teams channel"
az bot msteams show -g "$RG" -n "$BOT" -o none 2>/dev/null || az bot msteams create -g "$RG" -n "$BOT" -o none

cat <<EOF
Done. Bot app ID: $APP_ID (recorded in gcp/config.json)
Next: gcp/teams/create_wif.sh, then after GCP billing gcp/teams_relay/deploy.sh and
gcp/teams/set_endpoint.sh.
EOF
