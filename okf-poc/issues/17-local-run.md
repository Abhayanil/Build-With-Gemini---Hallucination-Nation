title: Makefile: one-command local workflow
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** `make test`, `make eval`, `make serve`, `make index`, `make demo` (loads the reference KB and serves it).

**Acceptance criteria**
- Works on a clean clone on macOS and Linux with only Python installed (document the venv step).
- `make demo` followed by the curl examples from `docs/API-EXAMPLES.md` works.
