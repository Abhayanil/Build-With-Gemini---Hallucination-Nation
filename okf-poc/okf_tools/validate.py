"""Validate a kb directory: schema per file, corpus integrity, and fact conflicts.

  python -m okf_tools.validate kb/        exit 0 clean, 1 problems (one per line: path: problem)
"""
from __future__ import annotations

import sys
from pathlib import Path

from pydantic import ValidationError

from okf import RelationKind, Status, load_entry, validate_corpus
from okf_tools.bookkeeper import find_conflicts


def check(kb_dir: str | Path) -> tuple[int, list[str]]:
    """Returns (entries loaded, problems)."""
    root, entries, problems = Path(kb_dir), [], []
    for p in sorted(root.rglob("*.md")):
        try:
            entries.append(load_entry(p))
        except ValidationError as e:
            problems.append(f"{p}: " + "; ".join(f"{'.'.join(map(str, x['loc'])) or 'entry'}: {x['msg']}"
                                                 for x in e.errors()))
        except ValueError as e:  # bad frontmatter / YAML
            problems.append(f"{p}: {e}")
    problems += [f"{root}: {m}" for m in validate_corpus(entries)]
    by_id = {e.id: e for e in entries}
    for d in entries:  # a correction must be approved before the entry it replaces stops being served
        for r in d.relations:
            old = by_id.get(r.target)
            if (r.kind == RelationKind.supersedes and old and old.status == Status.superseded
                    and d.status != Status.approved):
                problems.append(f"{root}: {old.id} is superseded by {d.id}, which is not approved yet "
                                f"(comment /approve on the PR)")
    problems += [f"{root}: conflict on {c.key}: {c.entries[0]}={c.values[0]!r} vs {c.entries[1]}={c.values[1]!r}"
                 for c in find_conflicts(entries)]
    return len(entries), problems


def main() -> None:
    kb = sys.argv[1] if len(sys.argv) > 1 else "kb"
    n, problems = check(kb)
    for p in problems:
        print(p)
    print(f"{n} entries, {len(problems)} problems", file=sys.stderr)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
