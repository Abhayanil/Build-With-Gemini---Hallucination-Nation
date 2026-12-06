# Hosting the intake server on Google Cloud

**Status: written, not run.** The code paths below are tested against in-memory fakes
(`tests/test_storage.py`, `tests/test_identity.py`). Nothing here has been run against a
real Google Cloud project. Treat every command as a draft to check as you go; the list at
the end says what to verify first.

Run locally, the server needs none of this: intakes are kept in memory, the requester is a
typed name, and the GitHub token comes from `.env`.

## What changes when hosted

| Concern | Local (default) | Hosted | Setting |
|---|---|---|---|
| Checked uploads waiting for their pull request | Memory of one process, newest 50 | Firestore collection `okf_intakes`; file contents in a Cloud Storage bucket | `OKF_STORAGE=cloud`, `OKF_GCS_BUCKET` |
| Unanswered questions (`POST /gaps`) | `gaps.jsonl` | Firestore collection `okf_gaps` | `OKF_STORAGE=cloud` |
| Who the requester is | The name typed on the page | The email in Identity-Aware Proxy's signed assertion | `OKF_AUTH=iap`, `OKF_IAP_AUDIENCE` |
| GitHub token | `.env` | Secret Manager, mounted as the `GITHUB_TOKEN` environment variable | `--set-secrets` |
| Gemini | API key in `.env` | Vertex AI through the service account | `GOOGLE_GENAI_USE_VERTEXAI=true` |

With `OKF_AUTH=iap` the server checks the `x-goog-iap-jwt-assertion` header on every request:
signature (ES256, against Google's published IAP keys), audience, issuer and expiry. A request
without a valid assertion gets 401. The plain `x-goog-authenticated-user-email` header is
never read. If the audience is not set, or the keys cannot be fetched, requests get 503
rather than being let through. The person who uploaded a document is the only one who can
open its pull request.

## Steps

Set these first. `PROJECT_NUMBER` is shown by `gcloud projects describe "$PROJECT"`.

```
PROJECT=your-project-id
PROJECT_NUMBER=123456789012
REGION=asia-south1
SERVICE=okf-intake
BUCKET="${PROJECT}-okf-intake"
SA="okf-intake-run@${PROJECT}.iam.gserviceaccount.com"
```

1. **APIs.**
   ```
   gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com firestore.googleapis.com storage.googleapis.com secretmanager.googleapis.com iap.googleapis.com aiplatform.googleapis.com --project "$PROJECT"
   ```
   Firestore must exist in Native mode (the voice agent's setup in `docs/deploy.md` at the
   repository root already creates it).

2. **Service account**, with only what the server uses.
   ```
   gcloud iam service-accounts create okf-intake-run --project "$PROJECT"
   gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role roles/datastore.user
   gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role roles/aiplatform.user
   ```

3. **Bucket for uploaded files**, private, emptied automatically. Uploads are only needed
   until the pull request is opened; the lifecycle rule removes what is left behind.
   ```
   gcloud storage buckets create "gs://$BUCKET" --project "$PROJECT" --location "$REGION" --uniform-bucket-level-access --public-access-prevention
   gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$SA" --role roles/storage.objectAdmin
   printf '{"rule":[{"action":{"type":"Delete"},"condition":{"age":2}}]}' > lifecycle.json
   gcloud storage buckets update "gs://$BUCKET" --lifecycle-file=lifecycle.json
   ```

4. **Expiry for stored intakes.** The server refuses an intake older than
   `OKF_INTAKE_TTL_HOURS` (default 24). This policy also deletes the records:
   ```
   gcloud firestore fields ttls update expire_time --collection-group=okf_intakes --enable-ttl --project "$PROJECT"
   ```

5. **GitHub token in Secret Manager.** Use a fine-grained token limited to this repository
   with Contents and Pull requests write (and Issues write if `OKF_GAPS_ISSUES` is on).
   Run the command, paste the token, press Enter, then Ctrl-D, so the token is never in
   your shell history:
   ```
   gcloud secrets create okf-github-token --project "$PROJECT" --replication-policy automatic --data-file=-
   gcloud secrets add-iam-policy-binding okf-github-token --project "$PROJECT" --member "serviceAccount:$SA" --role roles/secretmanager.secretAccessor
   ```
   No code reads Secret Manager: Cloud Run puts the secret in `GITHUB_TOKEN`, the variable
   `okf_tools/github_pr.py` already uses. To rotate, add a new secret version and redeploy.

6. **Deploy**, closed to the public, behind IAP. `okf-poc/Dockerfile` builds the image.
   ```
   gcloud run deploy "$SERVICE" --project "$PROJECT" --region "$REGION" --source okf-poc \
     --service-account "$SA" --no-allow-unauthenticated --iap \
     --min-instances 0 --max-instances 2 --memory 512Mi --timeout 120 \
     --set-secrets "GITHUB_TOKEN=okf-github-token:latest" \
     --set-env-vars "OKF_STORAGE=cloud,OKF_GCS_BUCKET=${BUCKET},OKF_AUTH=iap,OKF_IAP_AUDIENCE=/projects/${PROJECT_NUMBER}/locations/${REGION}/services/${SERVICE},GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=us-central1,GITHUB_REPO=sunilmorriesj/Build-With-Gemini---Hallucination-Nation,GITHUB_BASE=main,OKF_REPO_PATH=okf-poc"
   ```

7. **Let IAP call the service, then grant people access.** These are the same two commands
   as for the voice agent (`docs/deploy.md`, "Access"), with this service's name:
   ```
   gcloud run services add-iam-policy-binding "$SERVICE" --region "$REGION" --project "$PROJECT" --member "serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-iap.iam.gserviceaccount.com" --role roles/run.invoker
   gcloud iap web add-iam-policy-binding --resource-type cloud-run --service "$SERVICE" --region "$REGION" --project "$PROJECT" --member "user:someone@example.com" --role roles/iap.httpsResourceAccessor
   ```
   The notes there about accounts outside the organisation apply here too.

## Verify before relying on it

1. **The audience.** Open the service, then read one request's assertion audience from the
   logs or a debugger and compare it with `OKF_IAP_AUDIENCE`. The format above
   (`/projects/NUMBER/locations/REGION/services/NAME`) is what Google documents for IAP
   enabled directly on Cloud Run; behind a load balancer it is
   `/projects/NUMBER/global/backendServices/ID` instead. A wrong value shows as 401 on every
   request, never as open access.
2. **Sign-in works end to end:** `/api/health` returns your address in `user`; the page shows
   "Signed in as"; a pull request body says "submitted by" that address.
3. **Direct access is refused:** a request to the `run.app` URL without going through IAP
   gets 401 or 403, including one that sets `x-goog-authenticated-user-email` by hand.
4. **Two-instance flow:** upload, wait for the instance to scale to zero (or deploy a new
   revision), then open the pull request. It must still work; that is what Firestore and the
   bucket are for.
5. **Cleanup:** after the pull request opens, the Firestore record and the bucket objects
   under `intakes/<id>/` are gone.
6. **The image builds.** `okf-poc/Dockerfile` has not been built.

## Known limits

- The knowledge base the server checks against is the copy in the image, as of the deploy.
  Until it is redeployed after a merge, replacements and conflicts are checked against an
  older `kb/`. Redeploy after each knowledge merge, or add this service to the
  reindex-and-deploy workflow.
- The voice agent calling `/search` or `/gaps` on a service behind IAP needs its service
  account granted `roles/iap.httpsResourceAccessor` and must send an identity token. That
  wiring is not built.
- A gap's count is read, then written. Two instances recording the same question in the same
  instant can lose one count.
