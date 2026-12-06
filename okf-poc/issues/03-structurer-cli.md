title: Structurer: source document to draft entries (CLI)
labels: feature,agent-ready,day-1
milestone: Day 1
---
**Goal:** `python -m okf_tools.structurer inbox/dev/d04-price-list-2026-q4.md --out /tmp/draft/` writes draft entry files.

**Inputs:** `okf/` (schema, loader), decision record 001, prompts stored in `okf_tools/prompts/` (not inline).

**Acceptance criteria**
- Retry loop of at most 3, feeding the validation error text back to the model.
- Output is forced to `status: draft`, `approved_by` unset, `source.doc` set to the input path, regardless of what the model returns.
- Entry ids follow `<type-prefix>-<entity>[-<period>]` as in `evals/gold/dev.yaml`.
- Works against a fake LLM (no network) in tests: valid output, invalid-then-valid output, three invalid outputs (clear error, nothing written).
- Runs on all 10 dev docs with the chosen model; paste the schema-valid rate in the PR.

**Out of scope:** conflict detection (issue 06), injection hardening beyond forced draft (issue 04).
