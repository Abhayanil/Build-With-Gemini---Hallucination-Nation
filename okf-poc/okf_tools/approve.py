"""Approval step: a maintainer approves draft entries; replacements take effect at that moment.

  python -m okf_tools.approve kb --files kb/pricing_scheme/price-x.md ... --by <github-login>
  python -m okf_tools.approve kb --ids price-x,price-y --by <login> [--date 2027-01-01]

Approving sets status=approved, approved_by and approved_on on each draft, then applies the
drafts' `supersedes` links (old entries are end-dated, or marked superseded for a correction).
It refuses, and writes nothing, if the result has a broken link or a conflict involving the
approved entries. The `/approve` workflow (.github/workflows/okf-approve.yml) runs this.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from okf import Entry, Status, dump_entry, load_entry, validate_corpus
from okf_tools.bookkeeper import apply_supersession, find_conflicts


class ApprovalError(Exception):
    pass


def approve(entries: list[Entry], ids: set[str], approver: str, today: date) -> list[Entry]:
    """Pure function: returns the corpus after approval. Inputs are not mutated."""
    by_id = {e.id: e for e in entries}
    errors = [f"{i}: no such entry" for i in sorted(ids) if i not in by_id]
    errors += [f"{i}: is {by_id[i].status.value}, only drafts can be approved"
               for i in sorted(ids) if i in by_id and by_id[i].status != Status.draft]
    if not approver.strip():
        errors.append("approver login is empty")
    if errors:
        raise ApprovalError("\n".join(errors))
    stamped = [e.model_copy(update={"status": Status.approved, "approved_by": approver, "approved_on": today})
               if e.id in ids else e for e in entries]
    after = apply_supersession(stamped, sources=ids)
    problems = validate_corpus(after)
    problems += [f"conflict on {c.key}: {c.entries[0]}={c.values[0]!r} vs {c.entries[1]}={c.values[1]!r}"
                 for c in find_conflicts(after) if ids & set(c.entries)]
    if problems:
        raise ApprovalError("\n".join(problems))
    return after


def approve_dir(kb_dir: str | Path, ids: set[str], approver: str, today: date) -> list[tuple[Path, Entry, Entry]]:
    """Approve in place. Returns (path, before, after) for every file that changed."""
    paths = {}
    for p in sorted(Path(kb_dir).rglob("*.md")):
        e = load_entry(p)
        paths[e.id] = (p, e)
    after = approve([e for _, e in paths.values()], ids, approver, today)
    changed = [(paths[e.id][0], paths[e.id][1], e) for e in after if e != paths[e.id][1]]
    for p, _, e in changed:
        p.write_text(dump_entry(e), encoding="utf-8")
    return changed


def describe(before: Entry, after: Entry) -> str:
    if before.status != after.status and after.status == Status.approved:
        return f"approved {after.id}"
    if after.status == Status.superseded:
        return f"{after.id}: marked superseded (corrected)"
    return f"{after.id}: valid until {after.effective_to}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("kb")
    ap.add_argument("--by", required=True, help="GitHub login of the approving maintainer")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--ids", help="comma-separated entry ids")
    g.add_argument("--files", nargs="+", help="entry files (e.g. from the PR diff); drafts among them are approved")
    ap.add_argument("--date", default=None, help="approval date, YYYY-MM-DD (default today)")
    a = ap.parse_args()
    if a.ids is not None:
        ids = {i.strip() for i in a.ids.split(",") if i.strip()}
    else:
        ids = set()
        for f in a.files:
            p = Path(f)
            if p.suffix == ".md" and p.exists():
                e = load_entry(p)
                if e.status == Status.draft:
                    ids.add(e.id)
    if not ids:
        sys.exit("nothing to approve: no draft entries given")
    try:
        changed = approve_dir(a.kb, ids, a.by, date.fromisoformat(a.date) if a.date else date.today())
    except ApprovalError as e:
        print("Not approved:\n" + str(e))
        sys.exit(1)
    for _, before, after in changed:
        print(describe(before, after))


if __name__ == "__main__":
    main()
