# Hallucination Nation: Voice Knowledge & Decision Agent

A voice-to-voice agent on the Gemini Live API for field and support teams.
Ask in Hindi, Kannada, Tamil or English; get a spoken answer drawn only from an
approved, versioned knowledge base, with its source; confirm by voice to raise
a ticket or log a device fault.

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
  kb/               Knowledge loading, validation, retrieval
  ticketing/        Mock ticketing REST API
  live/             Gemini Live bridge, tools, answering and verifier
  app.py            FastAPI app
web/                Browser client (static, no build step)
scripts/            Knowledge validation and index build
tests/              Tests, one folder per component
data/               Runtime files (git-ignored)
```

See [docs/architecture.md](docs/architecture.md) and [docs/contracts.md](docs/contracts.md).

## Setup

Requires [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you).

```bash
uv sync
cp .env.example .env   # then set GEMINI_API_KEY
```

## Run

```bash
uv run python scripts/validate_kb.py
uv run python scripts/build_index.py
uv run uvicorn voice_agent.app:app --reload
```

Open http://127.0.0.1:8000 and allow microphone access.

## Test

```bash
uv run pytest
```
