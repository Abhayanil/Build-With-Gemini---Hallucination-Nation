title: Bookkeeper: conflict detection and supersession
labels: feature,agent-ready,day-1
milestone: Day 1
---
**Goal:** implement `okf_tools/bookkeeper.py` exactly as specified in `tests/contract/test_bookkeeper.py` (docstring has the rules).

**Acceptance criteria**
- `pytest tests/contract/test_bookkeeper.py` passes with no test skipped.
- `find_conflicts` returns nothing for the reference KB.
- Does not mutate its inputs.
- Do not edit the contract tests. If a rule seems wrong, open an issue labelled `needs-human`.
