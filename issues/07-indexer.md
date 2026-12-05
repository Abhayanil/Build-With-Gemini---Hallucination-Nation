title: Indexer: build the serving index from eligible entries
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** `python -m okf_tools.indexer kb/ --out <index>` builds a derived, rebuildable index.

**Inputs:** decision record 002 (retrieval approach), `okf.serving.eligible`.

**Acceptance criteria**
- Index contains every entry with status `approved` (eligibility by date is applied at query time so `as_of` can vary).
- Idempotent: running twice yields the same index.
- Deleting the index and rebuilding gives identical search results.
- Unit tests for the above.
