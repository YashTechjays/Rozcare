#!/usr/bin/env bash
# Deploy RozCare to Cloud Run as one service (API + WebSocket calls + SSE + built frontend).
#
# Usage (from the repo root, after `gcloud auth login`):
#   PROJECT=my-gcp-project REGION=asia-south1 ./infra/deploy.sh
#
# Secrets: if GEMINI_API_KEY / FRESHDESK_API_KEY / SALESFORCE_CLIENT_SECRET are set in your shell
# when you run this, they are added to Secret Manager as new versions (read from stdin, never
# echoed or written to disk). For Salesforce also export SALESFORCE_INSTANCE_URL and
# SALESFORCE_CLIENT_ID (not secret).
# Non-secret settings come from the variables below; edit them or export them before running.
set -euo pipefail

PROJECT="${PROJECT:?set PROJECT to your GCP project id}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-rozcare}"
REPO="${REPO:-rozcare}"
SA_NAME="${SA_NAME:-rozcare-run}"
SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/${SERVICE}:$(date +%Y%m%d-%H%M%S)"

# Vertex AI by default; set USE_VERTEXAI=false to use a Gemini API key from Secret Manager.
USE_VERTEXAI="${USE_VERTEXAI:-true}"
VERTEX_LOCATION="${VERTEX_LOCATION:-$REGION}"
GEMINI_LIVE_MODEL="${GEMINI_LIVE_MODEL:-gemini-3.8-live}"
GEMINI_TEXT_MODEL="${GEMINI_TEXT_MODEL:-}"
GEMINI_VOICE_NAME="${GEMINI_VOICE_NAME:-}"
FRESHDESK_DOMAIN="${FRESHDESK_DOMAIN:-}"
TICKETING_PROVIDER="${TICKETING_PROVIDER:-}"
SALESFORCE_INSTANCE_URL="${SALESFORCE_INSTANCE_URL:-}"
SALESFORCE_CLIENT_ID="${SALESFORCE_CLIENT_ID:-}"
PROVIDER_NAME="${PROVIDER_NAME:-RozCare Care Partners}"
FIRESTORE_DATABASE="${FIRESTORE_DATABASE:-(default)}"
# "firestore" (durable) or "memory" (JSON under /tmp in the instance; reseeds on restart).
STORE_BACKEND="${STORE_BACKEND:-firestore}"

gcloud config set project "$PROJECT" >/dev/null

echo "==> Enabling APIs"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com aiplatform.googleapis.com firestore.googleapis.com \
  secretmanager.googleapis.com

echo "==> Artifact Registry repo"
gcloud artifacts repositories describe "$REPO" --location "$REGION" >/dev/null 2>&1 ||
  gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION"

if [ "$STORE_BACKEND" = "firestore" ]; then
  echo "==> Firestore (Native mode)"
  gcloud firestore databases describe --database="$FIRESTORE_DATABASE" >/dev/null 2>&1 ||
    gcloud firestore databases create --database="$FIRESTORE_DATABASE" --location="$REGION" --type=firestore-native
fi

echo "==> Service account"
gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 ||
  gcloud iam service-accounts create "$SA_NAME" --display-name "RozCare Cloud Run"
for role in roles/aiplatform.user roles/datastore.user roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role "$role" \
    --condition=None >/dev/null
done

upsert_secret() { # name, value (from env); value is piped, never printed
  local name="$1" value="$2"
  [ -z "$value" ] && return 0
  gcloud secrets describe "$name" >/dev/null 2>&1 || gcloud secrets create "$name" --replication-policy automatic
  printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
  echo "    secret $name updated"
}
echo "==> Secrets"
upsert_secret rozcare-gemini-api-key "${GEMINI_API_KEY:-}"
upsert_secret rozcare-freshdesk-api-key "${FRESHDESK_API_KEY:-}"
upsert_secret rozcare-salesforce-client-secret "${SALESFORCE_CLIENT_SECRET:-}"

SECRETS=()
gcloud secrets describe rozcare-freshdesk-api-key >/dev/null 2>&1 &&
  SECRETS+=("FRESHDESK_API_KEY=rozcare-freshdesk-api-key:latest")
gcloud secrets describe rozcare-salesforce-client-secret >/dev/null 2>&1 &&
  SECRETS+=("SALESFORCE_CLIENT_SECRET=rozcare-salesforce-client-secret:latest")
if [ "$USE_VERTEXAI" != "true" ]; then
  SECRETS+=("GEMINI_API_KEY=rozcare-gemini-api-key:latest")
fi

echo "==> Build $IMAGE"
gcloud builds submit --tag "$IMAGE" .

echo "==> Deploy $SERVICE"
ENV_FILE="$(mktemp)"
trap 'rm -f "$ENV_FILE"' EXIT
cat >"$ENV_FILE" <<YAML
GOOGLE_GENAI_USE_VERTEXAI: "$USE_VERTEXAI"
GOOGLE_CLOUD_PROJECT: "$PROJECT"
GOOGLE_CLOUD_LOCATION: "$VERTEX_LOCATION"
GEMINI_LIVE_MODEL: "$GEMINI_LIVE_MODEL"
GEMINI_TEXT_MODEL: "$GEMINI_TEXT_MODEL"
GEMINI_VOICE_NAME: "$GEMINI_VOICE_NAME"
STORE_BACKEND: "$STORE_BACKEND"
DATA_DIR: "/tmp/rozcare/data"
LOG_DIR: "/tmp/rozcare/logs"
FIRESTORE_DATABASE: "$FIRESTORE_DATABASE"
FRESHDESK_DOMAIN: "$FRESHDESK_DOMAIN"
TICKETING_PROVIDER: "$TICKETING_PROVIDER"
SALESFORCE_INSTANCE_URL: "$SALESFORCE_INSTANCE_URL"
SALESFORCE_CLIENT_ID: "$SALESFORCE_CLIENT_ID"
PROVIDER_NAME: "$PROVIDER_NAME"
YAML

deploy_args=(
  --image "$IMAGE" --region "$REGION" --service-account "$SA"
  --allow-unauthenticated
  --min-instances 1 --max-instances 1   # one instance: live sessions and SSE share process memory
  --session-affinity --timeout 3600 --concurrency 80
  --cpu 1 --memory 1Gi --no-cpu-throttling
  --env-vars-file "$ENV_FILE"
)
[ ${#SECRETS[@]} -gt 0 ] && deploy_args+=(--set-secrets "$(IFS=,; echo "${SECRETS[*]}")")
gcloud run deploy "$SERVICE" "${deploy_args[@]}"

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')"
# Synthetic seed data is written by the app on first start when Firestore is empty.
echo "==> Done: $URL  (console)   $URL/call/kamla  (elder call page)"
