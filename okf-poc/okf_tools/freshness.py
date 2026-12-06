"""Freshness: which entries are past their `review_by` date and need a person to re-check them.

  python -m okf_tools.freshness kb                  # list them; exit 0
  python -m okf_tools.freshness kb --open-issues    # also open one GitHub issue each

An entry is stale when it is approved, has a `review_by` date before today and has not
already stopped applying. Entries without `review_by` are never reported.

`--open-issues` needs GITHUB_TOKEN and GITHUB_REPO. Each issue is titled
"Stale KB entry: <id>" and labelled `stale`; an entry that already has an open issue with
that title gets no second one. The entry's owner is named in the issue text: owners are
team names, not GitHub accounts, so nobody is assigned.
"""
from __future__ import annotations

import argparse
import os
from datetime import date

from okf import Entry, Status, load_corpus
from okf_tools import github_pr

LABEL = "stale"


def find_stale(entries: list[Entry], today: date) -> list[Entry]:
    """Approved entries still in use whose review date has passed, most overdue first. Pure."""
    stale = [e for e in entries
             if e.review_by is not None and e.review_by < today and e.status == Status.approved
             and (e.effective_to is None or e.effective_to >= today)]
    return sorted(stale, key=lambda e: (e.review_by, e.id))


def issue_title(entry: Entry) -> str:
    return f"Stale KB entry: {entry.id}"


def _issue_body(entry: Entry, today: date) -> str:
    return "\n".join([
        f"`{entry.id}` ({entry.title}) was due for review on {entry.review_by} "
        f"and is still served to the voice agent ({(today - entry.review_by).days} days overdue).", "",
        f"- Owner: {entry.owner}",
        f"- File: `kb/{entry.type.value}/{entry.id}.md`",
        f"- Source: `{entry.source.doc}`",
        f"- In force from {entry.effective_from}" + (f" to {entry.effective_to}" if entry.effective_to else ""),
        "", "Check the entry against its source. If it is still right, set a new `review_by`. "
        "If not, submit the corrected document through intake.",
        "", "Opened by okf-poc freshness check."])


def open_issues(stale: list[Entry], today: date) -> tuple[list[str], list[str]]:
    """Open an issue for each stale entry that has none. Returns (opened urls, skipped ids)."""
    repo = os.environ["GITHUB_REPO"]
    existing: set[str] = set()
    page = 1
    while True:  # every open issue with the label, so no entry gets a second one
        batch = github_pr._call("GET", f"/repos/{repo}/issues?state=open&labels={LABEL}&per_page=100&page={page}")
        existing |= {i["title"] for i in batch}
        if len(batch) < 100:
            break
        page += 1
    opened, skipped = [], []
    for e in stale:
        if issue_title(e) in existing:
            skipped.append(e.id)
            continue
        issue = github_pr._call("POST", f"/repos/{repo}/issues",
                                {"title": issue_title(e), "body": _issue_body(e, today), "labels": [LABEL]})
        opened.append(issue.get("html_url", ""))
    return opened, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="List entries past their review_by date.")
    ap.add_argument("kb", nargs="?", default="kb")
    ap.add_argument("--today", type=date.fromisoformat, default=None)
    ap.add_argument("--open-issues", action="store_true", help="open a GitHub issue for each (no duplicates)")
    a = ap.parse_args(argv)
    today = a.today or date.today()
    stale = find_stale(load_corpus(a.kb), today)
    for e in stale:
        print(f"STALE {e.id}: review was due {e.review_by} (owner: {e.owner})")
    if not stale:
        print("OK no entry is past its review date")
    if a.open_issues and stale:
        if not github_pr.configured():
            print("ERROR --open-issues needs GITHUB_TOKEN and GITHUB_REPO")
            return 1
        opened, skipped = open_issues(stale, today)
        print(f"{len(opened)} issue(s) opened, {len(skipped)} already open")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
