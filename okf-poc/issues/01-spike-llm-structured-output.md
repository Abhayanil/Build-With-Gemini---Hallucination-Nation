title: Spike: how reliably does the Nemotron model produce schema-valid OKF entries?
labels: spike,agent-ready,day-1
milestone: Day 1
---
**Time box:** 2 hours
**Question:** Which Nemotron model and endpoint (NVIDIA hosted API or local), with which settings, turns a source document into schema-valid draft entries?

**Read first:** `okf/schema.py`, `evals/gold/dev.yaml`, the dev documents in `inbox/dev/`, the provider's structured-output / JSON-mode docs.

**Do:** run each of the 10 dev documents through the candidate setup, up to 3 retries feeding validation errors back. Compare output to `evals/gold/dev.yaml`.

**Acceptance criteria**
- `docs/decisions/001-llm.md` lists model, endpoint, temperature, JSON mode used, and measured: valid-JSON rate, schema-valid rate (first try and after retries), and per-field accuracy vs gold, per document.
- The injection document (`d10`) result is reported separately.
- Recommendation with numbers.

**Kill criteria:** under 70% schema-valid after 3 retries. Then propose: split extraction per entry type, a larger or hosted model, or a simpler prompt, and re-measure.
**Out of scope:** writing the production structurer (issue 03).
