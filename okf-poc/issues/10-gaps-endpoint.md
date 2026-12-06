title: POST /gaps: record questions the agent could not answer
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** implement `/gaps` from the OpenAPI spec.

**Acceptance criteria**
- Dry-run mode (default) appends to a local file; configured mode creates a GitHub issue labelled `gap` using the `gh` CLI or API.
- Duplicate questions (same normalized text) increment a counter on the existing record instead of creating a new one.
- Stores no audio and no personal data; only question text, language, optional `transcript_id`.
- Tests for dedupe and for dry-run.
