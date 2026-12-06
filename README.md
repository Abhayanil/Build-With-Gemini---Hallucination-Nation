# Bolo: Voice Knowledge & Decision Agent

Bolo ("speak" in Hindi) is a voice-to-voice agent on the Gemini Live API for field and support teams,
built by team Hallucination Nation.
Ask in English, Hindi, Bengali, Marathi, Tamil, Kannada, Malayalam or Odia (Konkani and
Bhojpuri are best effort); get a spoken answer drawn only from an
approved, versioned knowledge base, with its source; confirm by voice to raise
a ticket, log a device fault or book an engineer visit.

Built for **Build with Gemini** (challenge: Voice-Powered Enterprise Knowledge & Decision Agent).

## Repository layout

```
docs/               Architecture, contracts, the idea submission
knowledge/
  entries/          Approved knowledge entries (Markdown + YAML front matter)
  drafts/           Captured tips awaiting review
src/voice_agent/
  contracts.py      Shared models and interfaces
  config.py         Settings
  genai_client.py   Gemini client factory (Vertex AI or API key)
  kb/               Knowledge loading, validation, retrieval
  ticketing/        Mock ticketing REST API
  workflows/        Plan engine for multi-step actions, entitlement, audit log
  live/             Gemini Live bridge, tools, answering and verifier
  app.py            FastAPI app
web/                Browser client (static, no build step)
scripts/            Knowledge validation, index build, evaluation
evals/              Question set for the evaluation
tests/              Tests, one folder per component
data/               Runtime files (git-ignored)
```

See [docs/architecture.md](docs/architecture.md) and [docs/contracts.md](docs/contracts.md).

## Setup

Requires [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you).

```bash
uv sync
cp .env.example .env
```

Then give the app Gemini access, one of:

- **Vertex AI (uses Google Cloud credits):** run `gcloud auth application-default login`,
  enable the Vertex AI API on your project, and set `GOOGLE_CLOUD_PROJECT` in `.env`.
- **Gemini API key:** set `GEMINI_API_KEY` in `.env` and `GOOGLE_GENAI_USE_VERTEXAI=false`.

Without either, tests and the knowledge search still work offline, but voice sessions cannot start.

## Run

```bash
uv run python scripts/sync_okf.py        # bring in entries from the OKF knowledge base (okf-poc/kb)
uv run python scripts/validate_kb.py
uv run python scripts/build_index.py
uv run uvicorn --app-dir src voice_agent.app:app --reload
```

**Adding knowledge:** open the Knowledge page (`/intake/`, the Talk / Knowledge switch in the header). Upload a document,
review the drafted entries and open a pull request. It needs `GITHUB_TOKEN` and `GITHUB_REPO`
in `.env` to open the pull request; without them it still drafts and checks. The pull request
also carries the synced `knowledge/` files, and `/approve` re-syncs them, so its checks pass.
Merging deploys it (`reindex-and-deploy`). To use it locally, `git pull`, then run the index
command above.

Open http://127.0.0.1:8000 and allow microphone access.

Rebuild the index (`scripts/build_index.py`) whenever entries change or you switch
Gemini credentials or embedding model.

## Noisy places and weak networks

Pick the room under the talk button before starting a session, or set the default for
everyone with `VOICE_PROFILE` in `.env`:

| Room | `VOICE_PROFILE` | What changes |
| --- | --- | --- |
| Auto | `auto` (default) | The Live API's own turn detection |
| Quiet | `quiet` | Reacts fast: for a desk or a headset |
| Noisy | `noisy` | A cough or a clatter does not interrupt the agent, and a pause of up to 900 ms (reading a serial off a label) does not end your turn |
| Hold to talk (default) | `ptt` | The agent listens only while you hold the microphone button, so background voices never start a turn. Pressing it interrupts the agent |

The session survives a recycled or dropped connection: it resumes the same conversation
(`LIVE_SESSION_RESUMPTION`, on by default) on both links, model service to server and server
to browser. A confirmation that was waiting for your yes is never saved by a reconnect.
The details are in [docs/contracts.md](docs/contracts.md), "Reconnecting".

## Cost

A Live session is billed for audio in both directions and for every model pass over the
conversation so far. These settings in `.env` reduce that. The ones that are off by default
change what the user hears or how answers are checked, so try them before you rely on them.

| Setting | Default | Effect |
| --- | --- | --- |
| `MAX_SESSION_SECONDS` | 180 | Hard cap on one session |
| `IDLE_CLOSE_SECONDS` | 60 | Closes a session nobody is using (no speech, typing or agent activity). 0 turns it off |
| `CLIENT_VAD_GATE` | false | The browser sends microphone audio only around speech (0.4 s before, 1.5 s after), not silence. Check it with your microphones: a gate that is too strict clips quiet speech |
| `HOLDING_GUARD` | speak | `speak`: when the model starts a lookup without a holding phrase, it is told to say one and call again, which is one more model pass. `tone`: the lookup is answered on the first call and the browser plays a short tone instead |
| `VERIFIER_MODEL` | empty | A cheaper model for the verifier pass of the answer pipeline. Every answer still has to pass it. Run `scripts/run_eval.py` before and after |
| `VERIFIER_NUMBER_CHECK` | false | Refuses a draft that states a number found in none of its cited passages, before the verifier is asked. It can only refuse more |

Hold-to-talk is also the cheapest way to listen: audio is sent only while the button is down.

## Host

To run it on Google Cloud (Cloud Run, Firestore, sign-in through IAP), see
[docs/deploy.md](docs/deploy.md).

## Measure

```bash
uv run python scripts/run_eval.py
```

Runs the questions in `evals/questions.yaml` through the answer pipeline against the
configured Gemini backend and reports accuracy, refusal rate and lookup time. It makes
text and embedding calls only (no audio), so it costs very little.

## Test

```bash
uv run pytest
```
