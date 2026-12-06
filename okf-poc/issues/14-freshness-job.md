title: Scheduled freshness check
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** a scheduled workflow opens one issue per entry whose `review_by` is in the past, labelled `stale`, assigned to the entry's owner team.

**Acceptance criteria**
- No duplicate issues for the same entry.
- Pure function `find_stale(entries, today)` with tests.
- Entries with no `review_by` are never reported.
