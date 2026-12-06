# Architecture (OKF side)

Framework-neutral on purpose. Choices that are not fixed here are decided by the
spikes in `issues/` and recorded as decision records in `docs/decisions/`.

## Principles
1. **Git is the source of truth.** Entries are reviewed through pull requests. The search
   index is derived and rebuildable.
2. **Agents propose, humans approve.** Agents only produce `status: draft`. `approved`
   requires `approved_by`, set when a human merges.
3. **Exact values live in `facts`.** Prices, months and codes are never only in prose.
4. **Source documents are untrusted input.** Text inside a document is data, never an
   instruction. Output is re-validated in code.
5. **One serving rule** (`okf/serving.py::eligible`) used everywhere.

## Entry model
Frontmatter fields: `id, type, title, entity, status, version, effective_from, effective_to,
owner, source, review_by, approved_by, languages, relations, facts` + markdown `body`.
Types: `product_spec`, `pricing_scheme`, `troubleshooting`, `warranty`.
Each type has required facts (see `okf/schema.py`).

## Time and replacement semantics
- **Serving eligibility** at date `as_of`: `status == approved` AND `effective_from <= as_of`
  AND (`effective_to` is unset OR `as_of <= effective_to`).
- **Time-based replacement** (new price list, new warranty policy): the new entry carries a
  `supersedes` relation; the bookkeeper sets the old entry's `effective_to = new.effective_from - 1 day`.
  The old entry stays `approved`, so past dates still resolve correctly.
- **Correction** (the old value was wrong): the old entry becomes `status: superseded`
  and is never served.
- **Correction by re-upload** (intake, in code): a draft whose `id` is already in the knowledge base is
  compared with that entry and its earlier versions. Identical: dropped as unchanged. Different: saved as
  `<id>-rN` with `version` N = current version + 1 and a `supersedes` link to the current entry.
  Drafts written by Gemini are compared on facts, dates and links only (wording varies between runs);
  ready-made entries are compared on title and body too.
- **Links to missing entries**: an unknown `supersedes` or `related` target blocks; an unknown
  `applies_to` target is a warning for the reviewer.
- **Conflict**: two non-superseded entries about the same subject (`type`, `entity`, plus
  `fault_code` / `scheme_name` where present) sharing a fact `key`,
  overlapping windows, different values and no `supersedes` link between them. A conflict
  blocks merge and needs a human.

## Flows
1. **Intake**: requester opens an issue form (or runs the CLI locally) with a source document.
2. **Structure**: structurer (LLM) writes draft entries to a branch. Validator runs, up to 3
   self-correction retries. Status is forced to `draft`.
3. **Check**: validator (schema, ids, relations) and bookkeeper (conflicts, supersession).
   PR gets a diff summary and a conflict report.
   Before the PR is written, every kb file it would write is compared (blob sha) with the base
   branch; if the branch has moved on for one of them the PR is refused, so an old local copy
   cannot overwrite newer work.
4. **Approve**: maintainer merges. Merge sets `approved` and `approved_by`.
5. **Publish**: indexer rebuilds from eligible entries.
6. **Serve**: `GET /search?q&lang&as_of`, `GET /entry/{id}` (`openapi/search-api.yaml`,
   `okf_tools/search.py`: rule-based, no index).
7. **Gaps**: `POST /gaps` records a question the voice agent could not answer, once, with a
   count; it opens a labelled issue when `OKF_GAPS_ISSUES` is set (`okf_tools/gaps.py`).
8. **Freshness**: a scheduled job opens issues for entries past `review_by`
   (`okf_tools/freshness.py`).
9. **Rollback**: `scripts/rollback.sh <pr-number>` reverts the PR on a branch; merging that
   rebuilds the index. Steps for 7 to 9 are in `docs/MAINTAINER.md`.

## Verification (owned by the tester, not the builder)
- Dev split: `inbox/dev/` + `evals/gold/dev.yaml` + `evals/queries.yaml` (visible to the builder).
- Held-out split: kept off the repo until the final evaluation run.
- Metrics: field-level accuracy vs answer key, conflict detection, as_of correctness,
  no-answer correctness, injection resistance, p50/p95 search latency.
