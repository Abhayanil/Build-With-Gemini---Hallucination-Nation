"""Validate a kb directory: schema per file, corpus integrity, and fact conflicts.

  python -m okf_tools.validate kb/        exit 0 clean, 1 problems (one per line: path: problem);
                                          warnings go to stderr and do not fail the check
"""
from __future__ import annotations

import sys
from pathlib import Path

from pydantic import ValidationError

from okf import RelationKind, Status, corpus_issues, load_entry, plain_errors
from okf_tools.bookkeeper import find_conflicts


def check_all(kb_dir: str | Path) -> tuple[int, list[str], list[str]]:
    """Returns (entries loaded, problems, warnings). Only problems fail the check."""
    root, entries, problems = Path(kb_dir), [], []
    for p in sorted(root.rglob("*.md")):
        try:
            entries.append(load_entry(p))
        except ValidationError as e:
            problems.append(f"{p}: " + "; ".join(plain_errors(e)))
        except ValueError as e:  # bad frontmatter / YAML
            problems.append(f"{p}: {e}")
    issues = corpus_issues(entries)
    problems += [f"{root}: {i.message}" for i in issues if not i.warning]
    by_id = {e.id: e for e in entries}
    for d in entries:  # a correction must be approved before the entry it replaces stops being served
        for r in d.relations:
            old = by_id.get(r.target)
            if (r.kind == RelationKind.supersedes and old and old.status == Status.superseded
                    and d.status != Status.approved):
                problems.append(f"{root}: {old.id} is superseded by {d.id}, which is not approved yet "
                                f"(comment /approve on the PR)")
    problems += [f"{root}: {c.entries[0]} and {c.entries[1]} disagree on {c.key} ({c.values[0]!r} vs "
                 f"{c.values[1]!r}) for the same subject and dates, and neither replaces the other. "
                 f"A person must decide which is right."
                 for c in find_conflicts(entries)]
    return len(entries), problems, [f"{root}: {i.message}" for i in issues if i.warning]


def check(kb_dir: str | Path) -> tuple[int, list[str]]:
    """Returns (entries loaded, problems)."""
    return check_all(kb_dir)[:2]


def main() -> None:
    kb = sys.argv[1] if len(sys.argv) > 1 else "kb"
    n, problems, warnings = check_all(kb)
    for p in problems:
        print(p)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    print(f"{n} entries, {len(problems)} problems, {len(warnings)} warnings", file=sys.stderr)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
