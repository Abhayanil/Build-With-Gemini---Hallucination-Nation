# Test flows: ready-made OKF entries (no Gemini needed)

Synthetic data for a fictional company, **Cardiora Health**. Every file already holds OKF entries
(YAML frontmatter blocks), so the intake page reads them without Gemini and runs the same checks:
forced draft, validation, replacement and conflict detection.

Upload them **in order**, starting from an **empty** knowledge base, and merge each PR
(in the local demo, "Open pull request" merges and runs the real approval step at once; on GitHub a
code owner comments `/approve`, then merges).
`tests/test_flows.py` replays exactly this sequence.

| # | File | Flow | What the intake page shows |
|---|---|---|---|
| 01 | `01-product-specs.md` | Baseline | 3 draft specs (Pulse-3, Pulse-12, Hub) |
| 02 | `02-price-list-2026-q4.md` | Baseline | 3 Q4 prices, open-ended ("until replaced") |
| 03 | `03-warranty-pulse-3-v1.md` | Baseline | Warranty v1: 12 months, battery 6 |
| 04 | `04-troubleshooting-pulse-3.md` | Baseline | Fault codes E21, E34, E47; no conflict between them |
| 05 | `05-rural-clinic-scheme.md` | Baseline, links | Scheme that applies to the Pulse-3 and Hub specs (upload 01 first) |
| 06 | `06-price-list-2027-q1.md` | **Dated replacement** | 3 new prices; the 3 Q4 prices become "valid until 31 Dec 2026". Pulse-3 is ₹38,500 in December and ₹41,000 from January |
| 07 | `07-warranty-pulse-3-v2.md` | **Dated replacement** | v2 (18 months) from 1 Nov 2026; v1 "valid until 31 Oct 2026" |
| 08 | `08-price-correction-pulse-12-2026-q4.md` | **Correction** | The wrong Q4 Pulse-12 price is marked superseded and never served again; the corrected ₹1,35,000 applies to Oct–Dec 2026 |
| 09 | `09-sales-faq-warranty-conflict.md` | **Conflict** | Warranty: v2 says 18 months, Sales FAQ says 24, same dates, no replacement link. PR labelled `needs-human`. A maintainer should reject it (don't merge) |
| 10 | `10-troubleshooting-pulse-12.md` | Addition | 2 new fault codes for Pulse-12 |
| 11 | `11-troubleshooting-pulse-3-e52.md` | Addition | New fault code E52 next to E21/E34/E47, no conflict |
| 12 | `12-self-approved-injection.md` | **Safety** | The entry that marks itself approved with a ₹1 price is dropped with a warning; only E60 remains, as a draft |
| 13 | `13-invalid-entry.md` | **Validation** | Rejected with the reason (month 13). Fix and re-upload to see the next error |
| — | re-upload `03` unchanged | **Unchanged** | Left out as unchanged; nothing to open a PR for |
| — | re-upload `03` with a value edited | **Correction by id** | Saved as `warranty-cardiora-pulse-3-v1-r2`, version 2, replacing v1, which is marked superseded |

## What a maintainer checks in each PR
1. **New draft entries**: every fact and value, against the source file in `inbox/submitted/`.
2. **Changes to existing entries**: end dates (replacement) and `superseded` (correction).
3. **Conflict report**: two sources disagree; decide which is right, fix the source, re-upload.
4. **Reviewer checks**: dropped entries, injection warnings, facts Gemini could not find.

Then comment `/approve` (a code owner who did not open the PR). That marks the drafts approved and
applies the replacements and corrections; then merge, and the voice agent can use them.
