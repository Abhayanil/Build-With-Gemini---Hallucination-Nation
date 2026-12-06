# Bolo: Voice Knowledge & Decision Agent

Bolo ("speak" in Hindi) is a voice-to-voice agent on the Gemini Live API for field and support teams,
built by team Hallucination Nation.
Ask in Hindi, Kannada, Tamil or English; get a spoken answer drawn only from an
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

Open http://127.0.0.1:8000 and allow microphone access.

Rebuild the index (`scripts/build_index.py`) whenever entries change or you switch
Gemini credentials or embedding model.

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
