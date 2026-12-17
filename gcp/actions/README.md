# Hotel actions service (Cloud Run)

Authorized write path for the four hotel actions ported from `fabric/notebooks/contracts.json`
and the Fabric/Databricks action notebooks:

| action_type | actions | target |
| --- | --- | --- |
| `reservation` | create, change, cancel | `guest_services.reservations` |
| `restaurant_reservation` | create, change, cancel | `guest_services.restaurant_reservations` |
| `billing_dispute` | open, update, resolve (`expected_record_version` required) | `guest_services.billing_disputes` |
| `service_request` | create, update, resolve; `scope` = `special_request` or `maintenance_request` | `special_requests` / `maintenance_requests` + `work_orders` |

## Flow

1. `POST /v1/actions/{type}:prepare` validates the typed request (pydantic, `extra=forbid`),
   authenticates the caller, authorizes the end user, and returns a summary plus a 10-minute
   HMAC confirmation token bound to the request hash, idempotency key, confirmation ID, action
   type, user UPN, and tenant. Nothing is written.
2. `POST /v1/actions/{type}:commit` with `{request, confirmation_token, mode}` re-runs all checks,
   verifies the token, and either runs the transaction (`sync`) or enqueues a Cloud Tasks HTTP
   task with an OIDC token to `/v1/tasks/execute` (`async`, 202). The task ID is derived from the
   idempotency key, so duplicate enqueues are de-duplicated.
3. The transaction is one BigQuery multi-statement script
   (`BEGIN TRANSACTION ... COMMIT TRANSACTION`, `EXCEPTION WHEN ERROR THEN ROLLBACK`):
   lock/state rows in `action_locks`, idempotency check (`IDEMPOTENCY_CONFLICT` on a reused key
   with a different body, replay otherwise), referential and `record_version` checks, the
   business MERGE (`record_version + 1`), `action_confirmations`, `idempotency_records`,
   `audit_events`, `action_sagas` (service requests), and the `action_request_ledger` row.
   All values are query parameters; only validated project/dataset names are interpolated.
4. Bounded retries (4 attempts, exponential backoff with jitter) for concurrent-transaction
   aborts, 429, and 5xx. Business conflicts return 409; validation failures 422. Failures are
   written to the ledger as `failed` (best effort).
5. Read-after-write verification reads the target row (`last_confirmation_id`,
   `record_version`), the confirmation status, and the ledger outcome before returning 200.

## Authorization

- Caller: Google-signed OIDC ID token (`Authorization: Bearer`), audience = service URL,
  `email_verified`, email in `ACTIONS_ALLOWED_CALLERS` (the agent's service account and the
  Cloud Tasks invoker). Cloud Run IAM (`--no-allow-unauthenticated`) is the first gate.
- End user (headers set by the agent from Agent Engine session state):
  `X-Hotel-User-Upn`, `X-Hotel-Tenant-Id` (must equal `ACTIONS_EXPECTED_TENANT_ID`),
  `X-Hotel-User-Scopes` (`hotel.<action_type>.write` required; `hotel.staff` for any guest),
  `X-Hotel-Authorized-Guest-Ids` (non-staff users may act only on these guests). Billing disputes
  and maintenance requests carry no guest ID, so they require `hotel.staff`.
- Explicit confirmation: the token from `:prepare` is required on `:commit` and on task execution.

## Deploy (after billing is enabled)

```bash
PROJECT=$(jq -r .project_id gcp/config.json); REGION=us-east4
GS=$(jq -r .datasets.guest_services gcp/config.json); OPS=$(jq -r .datasets.operations gcp/config.json)
TENANT=$(jq -r .teams.tenant_id gcp/config.json)

# Control tables (prod and test guest-services datasets).
for D in "$GS" "$(jq -r .datasets.test_guest_services gcp/config.json)"; do
  sed -e "s/PROJECT_ID/$PROJECT/g" -e "s/GUEST_SERVICES_DATASET/$D/g" gcp/actions/sql/ddl.sql |
    bq query --project_id="$PROJECT" --location="$REGION" --use_legacy_sql=false
done

gcloud iam service-accounts create hotel-actions --project "$PROJECT"
gcloud iam service-accounts create hotel-actions-tasks --project "$PROJECT"
openssl rand -base64 48 | gcloud secrets create hotel-actions-confirmation --data-file=- --project "$PROJECT"
gcloud tasks queues create hotel-actions --location "$REGION" --project "$PROJECT" \
  --max-attempts=5 --min-backoff=2s --max-backoff=60s

# Deterministic Cloud Run URL (https://SERVICE-PROJECT_NUMBER.REGION.run.app) = token audience.
NUM=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
URL="https://hotel-actions-$NUM.$REGION.run.app"
AGENT_SA=AGENT_SERVICE_ACCOUNT_EMAIL   # the Agent Engine runtime service account
gcloud run deploy hotel-actions --source gcp/actions --region "$REGION" --project "$PROJECT" \
  --no-allow-unauthenticated \
  --service-account "hotel-actions@$PROJECT.iam.gserviceaccount.com" \
  --set-secrets ACTIONS_CONFIRMATION_SECRET=hotel-actions-confirmation:latest \
  --set-env-vars "^;^ACTIONS_PROJECT_ID=$PROJECT;ACTIONS_OPERATIONS_DATASET=$OPS;ACTIONS_GUEST_SERVICES_DATASET=$GS;ACTIONS_BQ_LOCATION=$REGION;ACTIONS_EXPECTED_TENANT_ID=$TENANT;ACTIONS_AUDIENCE=$URL;ACTIONS_ALLOWED_CALLERS=$AGENT_SA,hotel-actions-tasks@$PROJECT.iam.gserviceaccount.com;ACTIONS_TASKS_QUEUE=hotel-actions;ACTIONS_TASKS_LOCATION=$REGION;ACTIONS_TASKS_INVOKER_SA=hotel-actions-tasks@$PROJECT.iam.gserviceaccount.com"
```

`^;^` switches the gcloud list delimiter so the comma-separated caller list survives
(`gcloud topic escaping`). Deterministic URL format:
https://docs.cloud.google.com/run/docs/triggering/https-request

IAM the operator must grant (not done by this repo): `roles/run.invoker` on the service to the
agent service account and `hotel-actions-tasks`; `roles/bigquery.dataEditor` on the two datasets
and `roles/bigquery.jobUser` on the project to `hotel-actions`; `roles/cloudtasks.enqueuer` and
`roles/iam.serviceAccountUser` on `hotel-actions-tasks` to `hotel-actions`;
`roles/secretmanager.secretAccessor` on the secret to `hotel-actions`.

## Tests

- Offline: `gcp/.venv/bin/python -m pytest tests/unit/test_gcp_actions.py -q`
- Live (billing required; writes only to `hotel_test_*`):
  `gcp/.venv/bin/python gcp/actions/live_test.py --confirm-live`
