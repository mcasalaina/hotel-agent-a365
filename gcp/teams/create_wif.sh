#!/usr/bin/env bash
# Create (or reconcile) the Google Workload Identity Federation pool and OIDC provider that trust
# the Entra tenant used by Teams. This is the analog of the Databricks account federation policy:
# the relay exchanges the signed-in user's Entra access token at Google STS for a federated token.
#
# Token facts the provider relies on (the app sets requestedAccessTokenVersion=2):
#   iss = https://login.microsoftonline.com/<tenant>/v2.0
#   aud = <bot app ID GUID>   (v2 access tokens use the client ID, not api://..., as audience)
#   oid, tid, preferred_username are always present in v2 access tokens.
#
# No IAM role bindings are made here; Terraform (gcp/infra) grants the federated principals.
# Idempotent. Needs only the IAM API.
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/lib.sh"

PROJECT=${PROJECT:-$(config_get project_id)}
TENANT=${TENANT:-$(config_get teams.tenant_id)}
APP_ID=${APP_ID:-$(config_get teams.bot_app_id)}
POOL=${POOL:-teams-entra}
PROVIDER=${PROVIDER:-entra-oidc}
: "${PROJECT:?Set PROJECT or project_id in gcp/config.json}"
: "${TENANT:?Set TENANT or teams.tenant_id in gcp/config.json}"

MAPPING="google.subject=assertion.oid,attribute.tid=assertion.tid,attribute.upn=assertion.preferred_username,attribute.oid=assertion.oid"
CONDITION="assertion.tid == '$TENANT'"
ISSUER="https://login.microsoftonline.com/$TENANT/v2.0"

echo "1. Workload identity pool $POOL"
if gcloud iam workload-identity-pools describe "$POOL" --location=global --project="$PROJECT" \
    --format="value(name)" --quiet >/dev/null 2>&1; then
  echo "   exists"
else
  gcloud iam workload-identity-pools create "$POOL" --location=global --project="$PROJECT" \
    --display-name="Teams Entra users" \
    --description="Entra ID users of the hotel Teams bot, exchanged by the Cloud Run relay" --quiet
fi

echo "2. OIDC provider $PROVIDER"
if [ -z "$APP_ID" ]; then
  echo "   skipped: teams.bot_app_id is empty. Run create_bot.sh first; the bot app ID is the audience." >&2
  exit 2
fi
COMMON=(--location=global --workload-identity-pool="$POOL" --project="$PROJECT"
  --issuer-uri="$ISSUER" --allowed-audiences="$APP_ID"
  --attribute-mapping="$MAPPING" --attribute-condition="$CONDITION" --quiet)
if gcloud iam workload-identity-pools providers describe "$PROVIDER" --location=global \
    --workload-identity-pool="$POOL" --project="$PROJECT" --format="value(name)" --quiet >/dev/null 2>&1; then
  gcloud iam workload-identity-pools providers update-oidc "$PROVIDER" "${COMMON[@]}"
else
  gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" "${COMMON[@]}" \
    --display-name="Entra ID (Teams bot)" \
    --description="Entra v2 access tokens for the hotel Teams bot app, restricted to one tenant"
fi

NUMBER=$(gcloud projects describe "$PROJECT" --format="value(projectNumber)" --quiet)
echo "STS audience: //iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/$POOL/providers/$PROVIDER"
