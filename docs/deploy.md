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
`MAX_SESSION_SECONDS` (default `180`).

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

- The index is built from the entries at deploy time. Editing an entry needs a redeploy.
- Index and app must use the same embedding model, so build the index with Vertex AI
  credentials (the default in `.env.example`), not a Gemini API key.
- Records made in local development (`data/ticketing.db`, `data/gaps.jsonl`,
  `knowledge/drafts/`) are not uploaded or migrated.
