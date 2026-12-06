# Hosting on Google Cloud

The app runs as one Cloud Run service. Nothing is stored on the service's disk:

| Piece | Where it lives |
|---|---|
| Web page, API and voice WebSocket | Cloud Run (scales to zero when idle) |
| Knowledge entries and search index | Inside the container image, read-only |
| Tickets, device faults | Firestore collections `tickets`, `faults` |
| Unanswered questions, captured tips | Firestore collections `gaps`, `tips` |
| Gemini Live, text and embedding models | Vertex AI, through the service account |
| Sign-in | None (`ACCESS=public`) or Identity-Aware Proxy (`ACCESS=iap`) |

`STORAGE_BACKEND=firestore` switches the stores; the image sets it. Local development keeps
the default, `local` (SQLite and files).

## One-time setup

Run these once per project, signed in with `gcloud auth login`.

```bash
export PROJECT=your-project-id
export REGION=asia-south1
```

Enable the services:

```bash
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com aiplatform.googleapis.com firestore.googleapis.com iap.googleapis.com --project "$PROJECT"
```

Create the Firestore database (Native mode):

```bash
gcloud firestore databases create --location="$REGION" --project "$PROJECT"
```

Create the account the service runs as, with access to Vertex AI and Firestore only:

```bash
gcloud iam service-accounts create voice-agent-run --display-name "Voice agent (Cloud Run)" --project "$PROJECT"
```

```bash
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:voice-agent-run@${PROJECT}.iam.gserviceaccount.com" --role roles/aiplatform.user
```

```bash
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:voice-agent-run@${PROJECT}.iam.gserviceaccount.com" --role roles/datastore.user
```

Let Cloud Build build the image. Source deploys build as the project's default compute
service account, which on newer projects cannot read the uploaded source until it has this
role (the project number comes from
`gcloud projects describe "$PROJECT" --format="value(projectNumber)"`):

```bash
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:PROJECT_NUMBER-compute@developer.gserviceaccount.com" --role roles/run.builder
```

## Deploy

The script validates the entries, builds the search index with your own credentials
(`gcloud auth application-default login`), then builds the image with Cloud Build and
deploys it. Run it again after any change to the code or the knowledge entries.

```bash
PROJECT=your-project-id scripts/deploy.sh
```

Optional settings: `REGION` (default `asia-south1`), `SERVICE` (default `voice-agent`),
`LIVE_REGION` (default `us-central1`), `TEXT_REGION` (default `asia-south1`),
`EMBEDDING_REGION` (default `asia-south1`), `MAX_SESSION_SECONDS` (default `180`).

The script refuses to build the index without Vertex AI (`build_index.py --require-gemini`):
the service embeds questions with Vertex AI and cannot search an index built offline.

## Let knowledge intake open pull requests

The Knowledge page sends drafted entries for approval as a GitHub pull request. On Cloud Run
it needs a GitHub token, kept in Secret Manager and never in an env var. Create a
fine-grained token for this repository only, with **Contents** and **Pull requests** set to
read and write, then run once:

```bash
gcloud services enable secretmanager.googleapis.com --project "$PROJECT"
```

```bash
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:voice-agent-run@${PROJECT}.iam.gserviceaccount.com" --role roles/secretmanager.secretAccessor --condition=None
```

Paste the token when the command waits, then press Enter and Ctrl-D:

```bash
gcloud secrets create github-token --data-file=- --project "$PROJECT"
```

Deploy again. `scripts/deploy.sh` attaches the secret and sets `GITHUB_REPO` from the git
remote. Before the secret exists, deploy with `GITHUB_TOKEN_SECRET=` (empty) to leave it out. To replace the token later, use `gcloud secrets versions add github-token
--data-file=-` and deploy again.

With `ACCESS=public` anyone with the link can open pull requests. They still need a
maintainer's approval before anything reaches the agent.

## Automatic reindex and deploy

`.github/workflows/reindex-deploy.yml` runs the same script from GitHub Actions:

- on every push to `main` that changes `okf-poc/kb/**` or `knowledge/**`, so an approved and
  merged knowledge change goes live without a manual deploy;
- by hand, from the Actions tab ("Run workflow"), on `main` only.

It runs the tests, then `scripts/deploy.sh`: validate the entries, `sync_okf.py --check`,
rebuild the index, deploy. If a step fails nothing is deployed and the current revision keeps
serving. To roll back a knowledge change, revert the commit on `main`; the workflow deploys
the reverted state.

Until it is set up, the workflow is skipped, not failed: its first job reports "Reindex and
deploy skipped" with the names of the missing repository variables, and the deploy job does
not run. It is set up for this project and has deployed successfully.

### One-time setup (Workload Identity Federation)

GitHub signs in to Google Cloud with a short-lived token, so no service account key is stored
anywhere. Do the first deploy by hand (above) before turning this on, so the service, the
Artifact Registry repository and the Firestore database already exist.

```bash
export PROJECT=your-project-id
export PROJECT_NUMBER=$(gcloud projects describe "$PROJECT" --format="value(projectNumber)")
export REPO=your-github-owner/your-repository
```

Create the account the workflow deploys as:

```bash
gcloud iam service-accounts create voice-agent-deploy --display-name "Voice agent (GitHub deploy)" --project "$PROJECT"
```

Give it what `scripts/deploy.sh` needs: embed the entries (Vertex AI), upload the source and
build it (Cloud Build, Cloud Storage, Artifact Registry), and deploy (Cloud Run). `run.admin`
rather than `run.developer` because `ACCESS=public` sets who may call the service:

```bash
for role in roles/aiplatform.user roles/run.admin roles/cloudbuild.builds.editor roles/storage.admin roles/artifactregistry.writer roles/serviceusage.serviceUsageConsumer; do gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:voice-agent-deploy@${PROJECT}.iam.gserviceaccount.com" --role "$role"; done
```

Let it deploy a service that runs as `voice-agent-run`, and start a build that runs as the
default compute account:

```bash
gcloud iam service-accounts add-iam-policy-binding "voice-agent-run@${PROJECT}.iam.gserviceaccount.com" --member "serviceAccount:voice-agent-deploy@${PROJECT}.iam.gserviceaccount.com" --role roles/iam.serviceAccountUser --project "$PROJECT"
```

```bash
gcloud iam service-accounts add-iam-policy-binding "${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" --member "serviceAccount:voice-agent-deploy@${PROJECT}.iam.gserviceaccount.com" --role roles/iam.serviceAccountUser --project "$PROJECT"
```

Create the identity pool and a provider that accepts tokens only from this repository's
`main` branch:

```bash
gcloud iam workload-identity-pools create github --location global --display-name "GitHub Actions" --project "$PROJECT"
```

```bash
gcloud iam workload-identity-pools providers create-oidc github --location global --workload-identity-pool github --issuer-uri "https://token.actions.githubusercontent.com" --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" --attribute-condition "assertion.repository == '${REPO}' && assertion.ref == 'refs/heads/main'" --project "$PROJECT"
```

Let workflows from the repository act as the deploy account:

```bash
gcloud iam service-accounts add-iam-policy-binding "voice-agent-deploy@${PROJECT}.iam.gserviceaccount.com" --member "principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/attribute.repository/${REPO}" --role roles/iam.workloadIdentityUser --project "$PROJECT"
```

Tell the workflow where to deploy. These are repository variables, not secrets: none of them
is a credential.

```bash
gh variable set GCP_PROJECT --body "$PROJECT"
```

```bash
gh variable set GCP_WORKLOAD_IDENTITY_PROVIDER --body "projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/providers/github"
```

```bash
gh variable set GCP_DEPLOY_SERVICE_ACCOUNT --body "voice-agent-deploy@${PROJECT}.iam.gserviceaccount.com"
```

Optional variables: `GCP_REGION` (default `asia-south1`), `CLOUD_RUN_SERVICE` (default
`voice-agent`), `DEPLOY_ACCESS` (`public` or `iap`, default `public`; set it to match how you
deploy by hand, or the workflow will change who can open the app).

Then start it once from the Actions tab and check the run. If a step is refused for a missing
permission, the error names the permission; grant the matching role to `voice-agent-deploy`.
To turn the automation off again, delete the `GCP_PROJECT` variable.

Things to know:

- Each run builds and deploys a new revision, also when nothing changed, and embeds every
  approved entry again. That is a few minutes of Cloud Build and a few hundred embedding
  requests per run.
- There is no nightly run (it was removed to save cost). The search filters entries by
  their dates on its own, so a price that starts on a later day needs no redeploy.

## Who can open it

`ACCESS` in the deploy script decides:

- `public` (the default for now): anyone with the link can open the app. There is no
  sign-in, so anyone who has the link can start voice sessions billed to the project and
  can read the ticket API. Share the link only with people you trust, and keep the budget
  alert on.
- `iap`: only Google accounts you grant access to get in, as described below.

```bash
ACCESS=iap PROJECT=your-project-id scripts/deploy.sh
```

With `iap`, nobody can use the app until you grant access. Enabling IAP directly on Cloud Run needs the project to belong to a Google
Cloud organisation.

Let IAP call the service (once; the project number is shown by
`gcloud projects describe "$PROJECT" --format="value(projectNumber)"`):

```bash
gcloud run services add-iam-policy-binding voice-agent --region "$REGION" --project "$PROJECT" --member "serviceAccount:service-PROJECT_NUMBER@gcp-sa-iap.iam.gserviceaccount.com" --role roles/run.invoker
```

If the project belongs to an organisation, its default "Domain restricted sharing" policy
lets you grant access only to the organisation's own members, so Gmail and other outside
accounts are refused with "do not belong to a permitted customer". To allow outside accounts
(contractors, Gmail users) on this project only, override the policy here; other projects
keep it:

```bash
gcloud services enable orgpolicy.googleapis.com --project "$PROJECT"
```

```bash
printf 'name: projects/%s/policies/iam.allowedPolicyMemberDomains\nspec:\n  rules:\n  - allowAll: true\n' "$PROJECT" > domain-policy.yaml && gcloud org-policies set-policy domain-policy.yaml
```

The change takes a minute or two to apply.

IAP's default (Google-managed) OAuth client also signs in only members of the organisation,
so outside accounts still see "You don't have access" until IAP uses your own OAuth client.
gcloud cannot set one for Cloud Run, so do this once in the Cloud Console:

1. **Google Auth Platform** (APIs & Services, OAuth consent screen): click Get started, name
   the app, set the audience to **External**, and finish. Under Audience, publish the app
   (In production). With only the sign-in scopes no Google verification is needed, and IAP
   still decides who gets in. Left in Testing, only the test users listed there can sign in.
2. **Clients**: create an OAuth client of type **Web application**. Copy its client ID and
   secret, then add this authorised redirect URI, with your client ID:
   `https://iap.googleapis.com/v1/oauth/clientIds/CLIENT_ID:handleRedirect`
3. **Security, Identity-Aware Proxy**: open the settings of the `voice-agent` Cloud Run
   resource, choose a custom OAuth client, enter the client ID and secret, and save.

Then open the service URL in a private window and sign in again.

People without Gmail can create a free Google
account for their existing email at accounts.google.com/signup. For contractors, grant
access to a Google Group once and manage its members, so removing someone is one change.

Then give a person, group or whole domain access:

```bash
gcloud iap web add-iam-policy-binding --resource-type cloud-run --service voice-agent --region "$REGION" --project "$PROJECT" --member "user:someone@example.com" --role roles/iap.httpsResourceAccessor
```

Open the service URL that the deploy prints. The browser asks for a Google sign-in, then
for microphone access.

## Costs to watch

- **Vertex AI** is the real spend, mainly the Live voice model, billed for session time.
  `MAX_SESSION_SECONDS` caps each session.
- **Cloud Run** bills only while a request (a voice session) is open; `--max-instances 2`
  in the deploy script caps how far it scales.
- **Firestore** bills per read and write; this app makes a handful per session.

Set a budget alert on the project in Billing so a surprise shows up early.

## Notes

- The index is built from the entries at deploy time, so an edited entry is spoken only
  after a deploy: by hand, or by the workflow above once it is set up. Entries with
  `effective_from` / `effective_to` need no deploy on the day they start or stop applying;
  the search filters on the date.
- An index built before entries had effective dates is searched without the date filter.
  Any deploy rebuilds it.
- The embedding model is called in `asia-south1` (`EMBEDDING_LOCATION`), next to the text
  model. A question's embedding is retried for at most about 2.5 seconds; after that the
  agent says it does not know. Building the index keeps its longer retries.
- Index and app must use the same embedding model, so build the index with Vertex AI
  credentials (the default in `.env.example`), not a Gemini API key.
- Records made in local development (`data/ticketing.db`, `data/gaps.jsonl`,
  `knowledge/drafts/`) are not uploaded or migrated.
