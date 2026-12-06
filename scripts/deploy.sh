#!/usr/bin/env bash
# Build the search index and deploy the app to Cloud Run. One-time setup: docs/deploy.md.
#
# Usage: PROJECT=my-project [REGION=asia-south1] [SERVICE=voice-agent] scripts/deploy.sh
set -euo pipefail

: "${PROJECT:?Set PROJECT to your Google Cloud project id}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-voice-agent}"
SERVICE_ACCOUNT="${SERVICE_ACCOUNT:-voice-agent-run@${PROJECT}.iam.gserviceaccount.com}"

cd "$(dirname "$0")/.."

# The index ships inside the image, so a new instance starts without re-embedding.
uv run python scripts/validate_kb.py
uv run python scripts/build_index.py

# --no-allow-unauthenticated --iap: only Google accounts you grant access to get in
# (docs/deploy.md).
# --timeout 300: a voice session is one long request; it must outlast MAX_SESSION_SECONDS.
gcloud run deploy "$SERVICE" \
  --project "$PROJECT" \
  --region "$REGION" \
  --source . \
  --service-account "$SERVICE_ACCOUNT" \
  --no-allow-unauthenticated \
  --iap \
  --min-instances 0 \
  --max-instances 2 \
  --memory 1Gi \
  --timeout 300 \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${LIVE_REGION:-us-central1},TEXT_LOCATION=${TEXT_REGION:-asia-south1},STORAGE_BACKEND=firestore,MAX_SESSION_SECONDS=${MAX_SESSION_SECONDS:-180}"
