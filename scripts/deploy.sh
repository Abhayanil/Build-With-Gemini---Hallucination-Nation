#!/usr/bin/env bash
# Build the search index and deploy the app to Cloud Run. One-time setup: docs/deploy.md.
#
# Usage: PROJECT=my-project [REGION=asia-south1] [SERVICE=voice-agent] [ACCESS=public|iap] scripts/deploy.sh
set -euo pipefail

: "${PROJECT:?Set PROJECT to your Google Cloud project id}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-voice-agent}"
SERVICE_ACCOUNT="${SERVICE_ACCOUNT:-voice-agent-run@${PROJECT}.iam.gserviceaccount.com}"
# Who can open the app:
#   public: anyone with the link. Every session bills Vertex AI, so keep the link private.
#   iap:    only Google accounts granted access through Identity-Aware Proxy (docs/deploy.md).
ACCESS="${ACCESS:-public}"
case "$ACCESS" in
  public) ACCESS_FLAGS=(--allow-unauthenticated --no-iap) ;;
  iap) ACCESS_FLAGS=(--no-allow-unauthenticated --iap) ;;
  *) echo "ACCESS must be public or iap" >&2; exit 1 ;;
esac

cd "$(dirname "$0")/.."

# The index ships inside the image, so a new instance starts without re-embedding.
uv run python scripts/validate_kb.py
# Never ship knowledge that has drifted from the OKF knowledge base.
uv run python scripts/sync_okf.py --check
# The service embeds questions with Vertex AI, so an index built offline would be useless.
uv run python scripts/build_index.py --require-gemini

# --timeout 300: a voice session is one long request; it must outlast MAX_SESSION_SECONDS.
gcloud run deploy "$SERVICE" \
  --project "$PROJECT" \
  --region "$REGION" \
  --source . \
  --service-account "$SERVICE_ACCOUNT" \
  "${ACCESS_FLAGS[@]}" \
  --min-instances 0 \
  --max-instances 2 \
  --memory 1Gi \
  --timeout 300 \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${LIVE_REGION:-us-central1},TEXT_LOCATION=${TEXT_REGION:-asia-south1},EMBEDDING_LOCATION=${EMBEDDING_REGION:-asia-south1},STORAGE_BACKEND=firestore,MAX_SESSION_SECONDS=${MAX_SESSION_SECONDS:-180}"
