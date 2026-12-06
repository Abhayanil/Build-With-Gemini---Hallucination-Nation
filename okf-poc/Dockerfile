# The intake server for Cloud Run (docs/DEPLOY.md). Not built or run yet: verify before use.
# Build context is okf-poc/ (gcloud run deploy --source okf-poc).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY okf ./okf
COPY okf_tools ./okf_tools
# The knowledge base new documents are checked against, as of this build.
COPY kb ./kb
# Editable, so the server finds kb/ next to the code as it does in a checkout.
RUN pip install --no-cache-dir -e ".[server,cloud]"

RUN useradd --create-home app
USER app

# Cloud Run sets PORT.
CMD ["sh", "-c", "exec uvicorn okf_tools.server:app --host 0.0.0.0 --port ${PORT:-8080}"]
