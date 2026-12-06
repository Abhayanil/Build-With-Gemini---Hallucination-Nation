# OKF POC: a maintained product-knowledge base for a voice agent

> **All data in this repository is synthetic.** The company ("Vireo Cardiac Systems"), its
> devices, prices, policies and documents are fictional. No real company data, customer
> data or secrets belong here. This repo is public by design.

A minimal **Open Knowledge Format (OKF)** and the flows that keep it correct:
intake, structuring, validation, conflict checks, human approval, indexing and a search API
that a voice agent can call.

## Layout
```
kb/                  approved + draft entries (one markdown file each)  <- filled by the pipeline;
                     the voice agent's copy is generated from it: run `uv run python scripts/sync_okf.py`
                     at the repo root after any change here (CI fails if the two differ)
inbox/dev/           raw synthetic source documents (dev split)
evals/               answer key, queries, eval runner
okf/                 schema, loader, serving rule (architect-owned, stable)
okf_tools/           structurer, bookkeeper, indexer, search API (builder-owned)
openapi/             search API contract (architect-owned)
tests/               tests; tests/contract/ skip until the builder implements a module
issues/              backlog (created as GitHub issues with scripts/create_issues.sh)
docs/ARCHITECTURE.md the design, roles and flows
```

## Roles
| Role | Does |
|---|---|
| Requester | Submits a source document or a correction (issue form) |
| Maintainer | Reviews the PR diff and conflict report; merges |
| Area owner | Required reviewer for their topic (CODEOWNERS) |
| Agents | Structurer, bookkeeper, coding agents. Open PRs; never merge; never set `approved` |

## Quickstart
```
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
python -m okf_tools.validate kb   # schema, ids, relations, conflicts (CI runs the same)
python evals/build_reference_kb.py /tmp/okf-reference-kb
python evals/run_eval.py     # scores okf_tools.search on the dev questions
```

## Intake page (upload a document, open a PR)
```
pip install -e ".[server]"
cp .env.example .env          # set GEMINI_API_KEY (or Vertex AI) and GITHUB_TOKEN / GITHUB_REPO
uvicorn okf_tools.server:app --port 8100
```
The voice agent also serves this page at `/intake/` (see `src/voice_agent/intake.py`), so a
separate server is only needed when working on okf-poc alone.

Open http://127.0.0.1:8100, upload a `.md`, `.txt` or `.pdf`. Gemini drafts entries; the bookkeeper
checks them against `kb/` (run `git pull` first); you review the drafts, replacements, conflicts and
warnings, then open a PR. The PR holds the source document (`inbox/submitted/`) and the new draft
entries. Conflicts add a `needs-human` label.

## Approval
A code owner of `okf-poc/kb/` (see `.github/CODEOWNERS`) who did not open the PR comments **`/approve`**.
The `okf-approve` workflow then marks the PR's drafts `approved` (`approved_by`, `approved_on`), applies
their replacements (old entries get an end date) and corrections (old entries become `superseded`), and
pushes that to the PR branch. It refuses, with the reason as a comment, if that would leave a conflict or
a broken link. Then merge; `scripts/sync_okf.py` and the reindex workflow carry the approved entries to
the voice agent. Locally: `python -m okf_tools.approve kb --ids <id,...> --by <login>`.
Replacements only take effect at approval, so a merged but unapproved PR never stops the current entry
from being served.
The same pipeline from the command line: `python -m okf_tools.intake <doc> --kb kb --dry-run`.

**Without Gemini:** upload a `.md` file that already holds OKF entries (one or more YAML frontmatter
blocks). It skips Gemini and gets the same checks. `inbox/test-flows/` is a ready-made set for a
fictional company that walks through baseline, dated replacement, correction, conflict, a
self-approving entry and a validation error, in order; see its README.

**Several documents at once:** choose or drop up to 10 files. They are checked in file-name
order, each against the ones before it, and go into one pull request.

## Search API, gaps, freshness, rollback
The same server answers `GET /search`, `GET /entry/{id}`, `POST /gaps` and `GET /health`
(`openapi/search-api.yaml`). The search is rule-based and needs no model or index.
`python -m okf_tools.freshness kb` lists entries past their `review_by` date, and
`scripts/rollback.sh <pr-number>` reverts a merged knowledge change. All of these are in
[docs/MAINTAINER.md](docs/MAINTAINER.md).

## Hosting
Local runs keep checked uploads in memory and take the requester's name from the page.
[docs/DEPLOY.md](docs/DEPLOY.md) describes running it on Cloud Run behind Identity-Aware
Proxy with uploads in Firestore and Cloud Storage and the GitHub token in Secret Manager.
Those steps are written and tested against fakes; they have not been run on Google Cloud.
