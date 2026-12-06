# Container image for Cloud Run. See docs/deploy.md.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

# Dependencies first, so editing the code does not reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY web ./web
# The knowledge entries and the search index built from them (scripts/deploy.sh builds the
# index before deploying). If the index is missing, the app builds it when it starts.
COPY knowledge ./knowledge
COPY data ./data
# The Knowledge page (/intake/): okf-poc's upload page, its checks and the knowledge base
# they compare against (voice_agent/intake.py). No GitHub token is set on the service, so
# the hosted page drafts, checks and searches but cannot open a pull request.
COPY okf-poc/okf ./okf-poc/okf
COPY okf-poc/okf_tools ./okf-poc/okf_tools
COPY okf-poc/kb ./okf-poc/kb
# Intake pull requests run the knowledge sync (voice_agent/intake.py).
COPY scripts/sync_okf.py ./scripts/sync_okf.py
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH" \
    STORAGE_BACKEND=firestore

# Cloud Run sets PORT.
CMD ["sh", "-c", "exec uvicorn voice_agent.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
