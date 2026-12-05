title: Search: implement okf_tools.search.search per the contract
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** `okf_tools/search.py::search(query, lang, as_of, kb_dir, limit=5)` as described in `evals/run_eval.py` and `openapi/search-api.yaml`.

**Acceptance criteria**
- `pytest tests/contract/test_search.py` passes with nothing skipped.
- `python evals/run_eval.py --kb /tmp/kb` reports `ineligible served: 0`, dev pass rate >= 85%, `as_of` and `troubleshooting` tags 100%.
- Abstains (empty list or score < 0.35) on `no-answer` queries.
- Hits include entry id, version, source and the facts dictionary (the voice agent cites these).
- Paste the eval output in the PR. Do not edit scoring or queries.
