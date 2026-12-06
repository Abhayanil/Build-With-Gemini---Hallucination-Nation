title: Intake: document in, reviewable change out
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** `python -m okf_tools.intake <doc> --dry-run` runs structurer, validator and bookkeeper and produces: draft entry files, supersession updates, and a PR body (diff summary plus conflict report).

**Acceptance criteria**
- Dry-run prints the PR body and writes files to a scratch directory.
- Non-dry-run creates a branch and a PR with `gh`.
- A conflict (see `evals/gold` traps, e.g. a second warranty value for the same entity) puts a `needs-human` label and a clear conflict section in the PR body.
- Tested end to end with a fake LLM.
