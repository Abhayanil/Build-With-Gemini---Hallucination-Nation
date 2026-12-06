title: Approval: maintainer approves, entries become approved
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** a CODEOWNER comments `/approve` on a KB PR; a workflow sets `status: approved` and `approved_by: <their login>` on the PR's entries, then the PR can merge.

**Acceptance criteria**
- Only users in CODEOWNERS for the changed paths can trigger it; others get a comment explaining.
- The author of the PR cannot approve their own PR.
- After merge, a workflow rebuilds the index.
- Tests for the entry-rewriting logic (pure function).
