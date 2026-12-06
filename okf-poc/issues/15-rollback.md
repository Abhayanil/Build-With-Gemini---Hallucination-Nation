title: Rollback: revert a KB change and rebuild
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** `scripts/rollback.sh <pr-number>` reverts the merge commit and rebuilds the index.

**Acceptance criteria**
- Dry-run mode shows what it would do.
- After rollback of the Q1-2027 price PR in a scratch repo, `as_of` queries return to the previous values (test using the reference KB).
- Documented in `docs/MAINTAINER.md`.
