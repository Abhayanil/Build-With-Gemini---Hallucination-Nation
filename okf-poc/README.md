# OKF POC: a maintained product-knowledge base for a voice agent

> **All data in this repository is synthetic.** The company ("Vireo Cardiac Systems"), its
> devices, prices, policies and documents are fictional. No real company data, customer
> data or secrets belong here. This repo is public by design.

A minimal **Open Knowledge Format (OKF)** and the flows that keep it correct:
intake, structuring, validation, conflict checks, human approval, indexing and a search API
that a voice agent can call.

## Layout
```
kb/                  approved + draft entries (one markdown file each)  <- filled by the pipeline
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
python evals/run_eval.py     # reports "not implemented" until okf_tools.search exists
```
