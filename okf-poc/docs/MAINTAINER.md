# Maintainer guide

Day-to-day tasks for whoever looks after `okf-poc/kb`. Commands run from `okf-poc/` unless
they start with `okf-poc/`.

## Roll back a merged knowledge change

Use this when a merged pull request put something wrong into the knowledge base.

```
git switch main && git pull
okf-poc/scripts/rollback.sh 123              # dry run: shows the commit and the files
okf-poc/scripts/rollback.sh 123 --execute    # reverts it on branch rollback/pr-123
git push -u origin rollback/pr-123           # then open a pull request and merge it
```

- The script finds the commit with `gh pr view`. Without the `gh` CLI, pass it yourself:
  `--commit <sha>`.
- It works for merge commits and squash merges.
- It creates a branch and never pushes or touches `main`. The rollback is reviewed and
  checked by CI like any other change.
- When `scripts/sync_okf.py` is present it re-runs it (and `scripts/build_vocabulary.py`) and
  commits what they change, so the voice agent's copy matches.
- The search index is rebuilt when the rollback pull request is merged: the
  `reindex-and-deploy` workflow runs on every change to `okf-poc/kb` or `knowledge/`. Until
  that workflow is set up (repository root `docs/deploy.md`), run `scripts/deploy.sh`.

What a rollback restores: the entries the pull request added are gone, and entries it
end-dated are open-ended again, so a question about a later date gets the earlier value
(`tests/test_rollback.py` checks this with the 2027 Q1 price list).

## Review dates (freshness)

An entry may carry `review_by: YYYY-MM-DD`. Once that date has passed and the entry is still
being served, it is stale: someone should check it against its source.

```
python -m okf_tools.freshness kb                 # list stale entries
python -m okf_tools.freshness kb --open-issues   # also open a GitHub issue for each
```

`--open-issues` needs `GITHUB_TOKEN` and `GITHUB_REPO`. Each issue is titled
"Stale KB entry: <id>" and labelled `stale`. An entry that already has an open issue gets no
second one. Entries without `review_by`, drafts, and entries that have already stopped
applying are never reported. The workflow `.github/workflows/okf-freshness.yml` runs this
every Monday.

To clear a stale entry: confirm it against the source and set a later `review_by` in a pull
request, or submit the corrected document through intake.

## Questions the agent could not answer (gaps)

The voice agent can report an unanswered question with `POST /gaps`
(`openapi/search-api.yaml`). The server stores the question text, its language, the date it
was asked about and an optional transcript id. It stores no audio and nothing about the
caller. The same question asked again raises a count instead of adding a record.

- Local run: records are lines in `gaps.jsonl` (`OKF_GAPS_FILE`).
- `OKF_GAPS_ISSUES=1` with GitHub configured: the first time a question is seen, an issue
  labelled `gap` is opened as well.
- Hosted with `OKF_STORAGE=cloud`: records are in the Firestore collection `okf_gaps`.

The voice agent does not call this endpoint yet; it writes its own `gaps` collection.

## Uploading several documents at once

On the intake page, choose or drop up to 10 files. They are checked in file-name order, each
against the knowledge base plus the documents before it, and go into one pull request. Name
the files in the order they apply (`01-…`, `02-…`): a price list must come before the list
that replaces it. `inbox/test-flows/` is numbered this way.

## Search API

`GET /search`, `GET /entry/{id}` and `GET /health` are served by the same server
(`uvicorn okf_tools.server:app --port 8100`).

```
curl 'http://127.0.0.1:8100/search?q=ECG-3%20ki%20price%20kitni%20hai&lang=hi-latn&as_of=2026-12-05'
curl 'http://127.0.0.1:8100/entry/price-vireo-ecg-3-2026-q4?as_of=2026-12-05'
curl 'http://127.0.0.1:8100/health'
curl -X POST 'http://127.0.0.1:8100/gaps' -H 'content-type: application/json' -d '{"question": "What is the price of the ECG-24?", "lang": "en"}'
```

The search is rule-based (`okf_tools/search.py`): it finds the product by its model name and
the kind of question from a word list (`okf_tools/search_terms.yaml`), then ranks by shared
words. Add words to the list to teach it new phrasing. It does not understand meaning, and
its word list was written with the dev questions in view, so the dev score says little about
unseen questions; run `python evals/run_eval.py --split heldout` before trusting it.

## Hosting

See [DEPLOY.md](DEPLOY.md).
