title: GitHub Action: kb-change-request issue creates a PR
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** when an issue with label `kb-change` is opened, a workflow runs the intake CLI and opens a PR linked to the issue.

**Acceptance criteria**
- Workflow file under `.github/workflows/`, secrets only via repository secrets, none in the repo.
- Failure posts a comment on the issue with the reason.
- Does not run for forks' issues without a maintainer label.
- Documented in `docs/MAINTAINER.md`.
