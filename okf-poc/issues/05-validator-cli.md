title: Validator CLI and CI gate
labels: feature,agent-ready,day-1
milestone: Day 1
---
**Goal:** `python -m okf_tools.validate kb/` loads every entry, runs schema checks plus `okf.validate_corpus`, prints problems, exits non-zero on any.

**Acceptance criteria**
- Output lists file path and problem, one per line.
- Exit codes: 0 clean, 1 problems.
- Unit tests with a good corpus and a corpus with a duplicate id, an unknown relation target and a schema violation.
- CI already calls the same functions; make the CLI the one place both use.
