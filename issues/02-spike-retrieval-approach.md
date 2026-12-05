title: Spike: keyword vs embeddings vs hybrid retrieval, including Hindi and Devanagari queries
labels: spike,agent-ready,day-1
milestone: Day 1
---
**Time box:** 2 hours
**Question:** What is the simplest retrieval approach that reaches the dev bar, including queries with no Latin product name (`no-latin-anchor` tag)?

**Do:** build the reference KB (`python evals/build_reference_kb.py /tmp/kb`). Try keyword/BM25-style, an embedding model, and a hybrid. Include at least one multilingual embedding option available on a free tier. Also test simple transliteration of product names.
Run `python evals/run_eval.py --kb /tmp/kb` for each (plug in via a throwaway `okf_tools/search.py`).

**Acceptance criteria**
- `docs/decisions/002-retrieval.md` with a table: approach, dev pass rate, per-tag results, p50/p95 latency, install and runtime cost.
- States the chosen approach and why it is the simplest that meets: dev >= 85%, `as_of` and `troubleshooting` tags 100%, `no-answer` queries abstain.
- Notes where exact identifiers (E21, ECG-3) are matched.

**Kill criteria:** if no option passes `no-latin-anchor`, report the best and what is missing.
