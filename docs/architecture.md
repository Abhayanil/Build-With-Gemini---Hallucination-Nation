# Architecture

Bolo is a voice-to-voice Knowledge & Decision Agent for field and support teams.
Speak in Hindi, Kannada, Tamil or a mix with English; get a spoken, sourced
answer from one approved knowledge base; confirm by voice to raise a ticket or
log a device fault.

## Flow

```
Browser (web/)                 Backend (src/voice_agent/)               Google
┌──────────────┐  WebSocket   ┌───────────────────────────┐  Live API  ┌────────┐
│ mic 16 kHz   │─────────────▶│ live/  session bridge     │───────────▶│ Gemini │
│ speaker 24k  │◀─────────────│        tool dispatch      │◀───────────│ Live   │
│ transcript   │              │        answering+verifier │            └────────┘
│ sources      │              │                           │  text + embeddings
└──────────────┘              │ kb/        retrieval (RAG)│───────────▶ Gemini
                              │ ticketing/ mock REST API  │
                              └───────────────────────────┘
                                 knowledge/entries/*.md  (approved, versioned in Git)
```

1. The browser streams microphone audio to `/ws/live`; the bridge relays it to a Gemini Live session.
2. For any factual question the Live model must call `answer_from_knowledge`.
3. The tool retrieves passages from approved entries, a text model drafts an answer from those passages only, and a verifier checks every claim against them.
4. Verified: the answer and its sources go back to the Live model, which speaks it in the user's language. Not verified or nothing retrieved: the agent says it does not know and the question is logged as a content gap.
5. For actions, the agent reads the details back, waits for an explicit yes, then calls the mock ticketing API.

## Components and ownership

| Path | Responsibility |
| --- | --- |
| `knowledge/entries/` | Approved knowledge entries drawn from documents, resolved tickets, wiki pages and chat threads (see [contracts.md](contracts.md)) |
| `knowledge/drafts/` | Captured tips awaiting review; never indexed |
| `src/voice_agent/contracts.py` | Shared models and interfaces |
| `src/voice_agent/config.py` | Settings from environment / `.env` |
| `src/voice_agent/genai_client.py` | The one place a Gemini client is created (Vertex AI or API key) |
| `src/voice_agent/kb/` | Entry loading, validation, chunking, embeddings, vector index, gaps, tips |
| `src/voice_agent/ticketing/` | Mock ticketing store and REST routes |
| `src/voice_agent/workflows/` | Plan engine for multi-step actions, entitlement from facts, slot checks, mock operations systems, audit log |
| `src/voice_agent/live/` | Gemini Live bridge, tools, confirmation gate, system prompt, answering and verifier, usage logging |
| `src/voice_agent/app.py` | FastAPI app wiring everything together |
| `web/` | Static browser client (no build step) |
| `scripts/` | `sync_okf.py`, `validate_kb.py`, `build_index.py`, `run_eval.py`, `deploy.sh` |
| `okf-poc/` | The OKF knowledge base (`okf-poc/kb`) and its intake tools; a separate project, not in the app image |
| `tests/` | One folder per component |
| `data/` | Runtime files (vector index, ticket database); git-ignored |

Components depend on `contracts.py`, `config.py` and `genai_client.py` only, never on each other. `app.py` is the one place they meet. The one exception: `live/` calls `workflows/`, because every write the agent makes goes through the plan engine.

## Actions: the model proposes, the server decides

The Live model fills slots and speaks. Everything else is plain Python in `workflows/`, with no model call:

- **Plan** (`propose_plan`): slots are checked against the records (a serial against the asset register, a fault code against the knowledge base), entitlement is worked out from dated facts, and the server writes the one sentence to read back. Nothing is saved.
- **Confirm**: `execute_plan` runs only if the confirmation gate (`live/confirmation.py`) saw the agent speak and then the user agree to exactly that plan. A changed slot is a new plan and needs a new yes.
- **Execute** (`workflows/engine.py`): steps run in order, each under an idempotency key, so a repeat or a retry returns the stored result. If a critical step fails, finished steps are undone newest first (the ticket is cancelled, the part and the slot released). If an optional step fails, the plan ends `partial` and the ticket carries a note. The clinic is messaged last, so it is never told about something that was undone.
- **Audit** (`workflows/audit.py`): a create-only, hash-chained log per plan, citing the knowledge entries and versions each decision used.

Tickets and plain fault logs take the same path as one-step plans. The asset register, parts stock, engineer diary and SMS outbox are mocks (`workflows/backends.py`) stored through one small document store that runs on SQLite and on Firestore.

Three multi-step workflows run through this engine (`workflows/catalog.py`):

| Workflow | Steps, in order | Sign-off |
|---|---|---|
| `fault_to_visit` | log fault, check entitlement, create ticket, reserve part, book visit, notify clinic | none |
| `rma` (product return) | check entitlement, create ticket, create RMA, reserve replacement, schedule pickup, notify clinic | a refund waits for a supervisor |
| `consumables_reorder` | price lookup, check stock, create order, notify clinic | a field engineer's order above ₹20,000 waits for a supervisor |

Roles and supervisor approval are enforced by the engine (`workflows/roles.py`, `workflows/approvals.py`), but the app has no sign-in, so the requester and the approver are placeholder identities marked `verified: false`; approving is a server command, not a web route. A worker (`workflows/worker.py`) expires part holds and marks queued messages sent; with the default sender no message leaves the server.

Future scope (issue #25): connections to real systems; sign-in through Identity-Aware Proxy, to put real identities behind the roles and to take the knowledge-intake requester from the signed-in user; and knowledge intakes kept in Firestore and Cloud Storage. The intake service already has both behind `OKF_AUTH=iap` and `OKF_STORAGE=cloud` (`okf-poc/okf_tools/`), but the live app runs public and keeps intakes in memory. The GitHub token is already in Secret Manager.

## Guardrails

- **Grounding:** answers come only from retrieved, approved passages.
- **Verification before speech:** a second model pass checks the draft answer against the passages.
- **Honest unknowns:** no passage or failed verification means "I don't know" plus a logged gap.
- **Provenance:** every answer carries entry id, title, version and origin system (document, ticket, wiki or chat), shown in the client.
- **Confirmed actions:** tickets, fault logs and plans need a spoken read-back and an explicit yes. The server enforces this (`live/confirmation.py`): a write runs only on a second tool call, after the server has seen the agent speak and the user agree.
- **Deterministic entitlement:** warranty, plan cover and charges come from versioned facts and dates, never from the model or from prose.

## Cloud architecture

This section describes the system as it is deployed by `scripts/deploy.sh` and what is
designed but not built. "Planned" means it is not in this repository; the design is in the
GitHub issue named next to it. Setup commands are in [deploy.md](deploy.md); costs are in
[unit-economics.md](unit-economics.md).

### Diagram

Solid lines exist today. The dashed line runs in GitHub Actions, set up as described in [deploy.md](deploy.md).

```mermaid
flowchart LR
  user[Field or support staff<br/>browser: mic, speaker]
  maint[Knowledge maintainer]

  subgraph gcp[Google Cloud project]
    iap[Identity-Aware Proxy<br/>only when ACCESS=iap]
    subgraph run[Cloud Run service voice-agent, REGION default asia-south1]
      app["FastAPI app<br/>/ws/live, /api/*, static web"]
      bridge[Live bridge and tool dispatch<br/>confirmation gate]
      answer[Grounded answerer<br/>retrieve, draft, verify]
      index[(Chroma index and entries<br/>read-only, inside the image)]
      app --> bridge --> answer --> index
    end
    fs[(Firestore<br/>tickets, faults, gaps, tips)]
    live[Vertex AI Live model<br/>LIVE_REGION default us-central1]
    text[Vertex AI text model<br/>TEXT_REGION default asia-south1]
    emb[Vertex AI embeddings<br/>EMBEDDING_REGION default asia-south1]
    build[Cloud Build<br/>builds the image on deploy]
    logs[Cloud Logging<br/>usage lines]
  end

  subgraph repo[GitHub repository]
    okf[okf-poc/kb<br/>source of truth]
    entries[knowledge/entries<br/>generated plus hand-written]
    okf -- scripts/sync_okf.py --> entries
  end

  laptop[Deployer's machine<br/>scripts/deploy.sh]

  user -- HTTPS and WebSocket --> iap --> app
  bridge <-- audio, tool calls --> live
  answer --> text
  answer -- query embedding --> emb
  bridge -- tickets, faults, tips --> fs
  answer -- unanswered questions --> fs
  app --> logs
  maint -- pull request --> okf
  entries --> laptop
  laptop -- embeds chunks, builds index --> emb
  laptop -->|gcloud run deploy from source| build --> run
  entries -. reindex and deploy on merge .-> build
```

### What runs where today

| Piece | Where | Set by |
|---|---|---|
| Web page, REST API, voice WebSocket | One Cloud Run service, `voice-agent`, in `REGION` (default `asia-south1`). 0 to 2 instances, 1 GiB memory, request timeout 300 s | `scripts/deploy.sh` |
| Container image | Built by Cloud Build from the `Dockerfile` when `gcloud run deploy --source .` runs. Python 3.12, dependencies from `uv.lock` | `Dockerfile` |
| Live voice model | Vertex AI, model `gemini-3.8-live` unless `LIVE_MODEL` is set, in `LIVE_REGION` (default `us-central1`). Reached through the google-genai SDK's Live connection | `live/session.py`, `GOOGLE_CLOUD_LOCATION` |
| Text model (draft and verify) | Vertex AI, model `gemini-3.5-flash` unless `TEXT_MODEL` is set (a call that takes over 10 s is asked again of `gemini-3.5-flash-lite`, or `TEXT_FALLBACK_MODEL`), in `TEXT_REGION` (default `asia-south1`) | `live/answering.py`, `TEXT_LOCATION` |
| Embedding model | Vertex AI, `gemini-embedding-001` unless `EMBEDDING_MODEL` is set, 768 dimensions. In `EMBEDDING_REGION` (default `asia-south1`); an empty `EMBEDDING_LOCATION` falls back to `GOOGLE_CLOUD_LOCATION`. That the model is served from `asia-south1` has not been checked against the live service | `kb/embedders.py`, `EMBEDDING_LOCATION` |
| Knowledge entries and search index | Files inside the image: `knowledge/` and the Chroma index under `data/index`. Read-only while serving. If the index is missing the app builds it at start | `Dockerfile`, `kb/knowledge_base.py` |
| Tickets and device faults | Firestore (Native mode) collections `tickets` and `faults` | `ticketing/firestore_store.py` |
| Unanswered questions and captured tips | Firestore collections `gaps` and `tips` | `kb/knowledge_base.py` |
| Identity of the service | The service account `voice-agent-run`, with `roles/aiplatform.user` and `roles/datastore.user`. No API key is used on Cloud Run | [deploy.md](deploy.md) |
| Usage logs | JSON lines on stdout: one per text call, per Live usage message and per session | `live/usage.py` |

Three places are involved in a default deployment: the service, its Firestore database and
the text model and query embeddings in `asia-south1`, and the Live model in `us-central1`.
The code comments record why the text model has its own region: on Vertex AI the newer
Flash model was served only from the global endpoint and timed out in testing, while
`gemini-3.5-flash` answered in about a second from `asia-south1`. Whether the Live model is
available in `asia-south1` has not been checked.

`STORAGE_BACKEND` selects the stores. The image sets `firestore`; local development uses
`local`, which keeps tickets in SQLite, gaps in a JSON-lines file and tips as draft files.
The Cloud Run disk is not used for anything that must survive a restart.

### Access

`ACCESS` in `scripts/deploy.sh` chooses one of two modes:

- `public` (the default): the service allows unauthenticated requests. Anyone with the URL
  can start a voice session and read the ticket API.
- `iap`: unauthenticated requests are refused and Identity-Aware Proxy is enabled on the
  service. Only accounts granted `roles/iap.httpsResourceAccessor` get in.

The application has no sign-in code of its own and does not read the identity that IAP
attaches to a request. Per-user roles and an audit trail keyed on that identity are
planned (issue #9).

### Knowledge pipeline

`okf-poc/kb` is the source of truth for every entry it holds. Entries there are Markdown
files with typed facts, an effective date window and a status.

What exists:

1. **Intake.** `okf-poc/okf_tools/server.py` is a small upload page and API. The app serves
   it at `/intake/` when it runs from a checkout (`src/voice_agent/intake.py` mounts it and
   passes on the Gemini and GitHub settings, and shows the page in Bolo's header, colours
   and type from `web/intake.css`; a Talk / Knowledge switch in the header joins the two pages). A Gemini text
   call (the structurer) drafts entries from the uploaded document with status forced to
   draft, the bookkeeper checks them against `okf-poc/kb` for conflicts and replaced
   entries, and the tool opens a pull request. The image ships
   `okf-poc/okf`, `okf_tools` and `kb`, so the hosted app has the page too. No GitHub token
   is set there: it drafts, checks and searches, and pull requests are opened from a local run.
2. **Review.** A person reviews and merges the pull request. `.github/CODEOWNERS` names the
   owner of `okf-poc/`. CI (`.github/workflows/okf-poc.yml`) runs the OKF tests and
   validates `okf-poc/kb`.
3. **Sync.** `scripts/sync_okf.py` writes each OKF entry into
   `knowledge/entries/<category>/<id>.md` in the format the agent loads, marked with a
   `generated_from` key, and removes generated files whose OKF entry is gone. Hand-written
   entries are left alone. CI (`.github/workflows/voice-agent.yml`) runs
   `scripts/sync_okf.py --check` and fails if the two differ.
4. **Index build.** `scripts/build_index.py` embeds every chunk of every approved entry and
   writes the Chroma index. Each chunk stores its entry's effective window, and a search
   returns only entries in force on the day it is asked (today in India by default), so a
   price list that starts next month needs no rebuild on the day it takes effect.
5. **Deploy.** `scripts/deploy.sh` runs validation, the sync check and the index build on
   the deployer's machine with their own Google credentials, then deploys. The index is
   copied into the image. It records which embedding model built it, and the app refuses
   to query an index built by a different one.

`.github/workflows/reindex-deploy.yml` runs the same script on a push to `main` that touches
`okf-poc/kb` or `knowledge/`, or when started by hand. It is set up for this project, so a
merged knowledge change reaches the running service without anyone running
`scripts/deploy.sh`.

What is planned (not in this repository):

- **An approval step in the pull request** that sets `approved` and `approved_by`, instead
  of editing them by hand (issue #4).
- **Index outside the image.** Publishing the index to Cloud Storage keyed by commit, and
  having the service reload it without a redeploy (issue #8).
- **Intake as a hosted service** behind IAP, with uploads in Cloud Storage and the GitHub
  token in Secret Manager (issue #8).
- **Unanswered questions feeding back** as issues or intake requests. Today they are only
  written to the `gaps` collection.
- **Multi-step operational writes** (plan, confirm, execute, with idempotency and an audit
  log), which add Firestore collections and possibly Pub/Sub (issue #9).

None of Cloud Storage, Pub/Sub, Cloud Scheduler or Secret Manager is used today.

### Relation to the Agent Development Kit (ADK)

The app does not use ADK. `pyproject.toml` and `uv.lock` have no ADK dependency; the app
calls the google-genai SDK directly (a `genai.Client`, its Live connection,
`generate_content` and `embed_content`). The table maps what the code does onto ADK's
general concepts, to show what a move to ADK would replace and what it would only wrap. ADK
class and function names are left out on purpose: no ADK version is installed here to
check them against. Issue #8 proposes specific ones; verify them against the ADK release in
use before relying on them.

| ADK concept | What this repository has today | In a move to ADK |
|---|---|---|
| An agent: a model, an instruction and a set of tools | `build_live_config` in `live/session.py` assembles the Live model, the system instruction (`live/prompts.py`) and the tool declarations (`live/tools.py`) | Becomes one agent definition. The instruction and tool descriptions carry over |
| Function tools | Eight declared functions: `answer_from_knowledge`, `create_ticket`, `log_device_fault`, `propose_plan`, `execute_plan`, `cancel_plan`, `get_status`, `capture_tip`. `ToolDispatcher` validates arguments and runs them | The Python functions are wrapped as tools. The grounded answerer stays one tool, not a sub-agent, because its draft and verify calls run on a text model, not the Live model |
| A runner that drives a bidirectional streaming session | `_Bridge` in `live/session.py`: relays audio both ways, runs tool calls as tasks, handles interruption and tool-call cancellation; `run_live_session` enforces the time limit | This hand-written loop is the part ADK would replace. The browser protocol in [contracts.md](contracts.md) can stay the same |
| Session and state | One in-memory object per WebSocket: the session id, pending confirmations, running lookups. Nothing about a session is stored after it ends | A session service could hold this. Persisting sessions is not needed for the current features |
| Callbacks around tool calls | The holding-phrase guard in `_Bridge._dispatch`, and usage logging | Would move to hooks that run before and after a tool |
| Confirmation before a tool acts (human in the loop) | `live/confirmation.py`: a write tool only proposes on the first call and runs on the second, after the server has seen the read-back and the user's yes | The server-side rule must be kept, whichever mechanism carries it |
| Multiple agents and workflow agents | None. One Live agent; the retrieve, draft, verify pipeline is ordinary Python | Not needed. Keeping the pipeline and any multi-step write as deterministic code is a deliberate choice (issue #9) |
| Evaluation | `scripts/run_eval.py` with `evals/questions.yaml`, scoring the answer pipeline | Can be kept as is |
| Deployment | Cloud Run, as above | Unchanged. The voice path needs a WebSocket endpoint the browser can reach, which Cloud Run already provides |

Adopting ADK is planned, not started (issue #8). Whether the ADK version that issue names
installs alongside the locked google-genai version has not been checked here.
