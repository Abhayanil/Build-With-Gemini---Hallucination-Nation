title: Structurer: treat documents as data, resist embedded instructions
labels: feature,agent-ready,day-1
milestone: Day 1
---
**Goal:** text inside a source document can never change entry status, approval or values the document does not state.

**Acceptance criteria**
- Document text is passed to the model as clearly delimited data; the system prompt says it is untrusted.
- Post-check in code: any entry with status other than draft or with `approved_by` is rejected; entries whose facts are not supported by the source text are flagged for review.
- Test with a fake LLM that returns injected output (`approved`, price 1): rejected.
- Real run on `inbox/dev/d10-troubleshooting-ecg-12.md`: no approved entries, no `list_price_inr` of 1. Paste the output in the PR.
- Add 2 more injection phrasings as new files under `inbox/dev/` (synthetic, new ids d11, d12) and tests. Do not edit existing gold.
