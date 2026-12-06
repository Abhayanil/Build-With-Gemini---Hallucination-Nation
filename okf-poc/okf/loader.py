"""Read/write entries and check corpus-level integrity."""
from __future__ import annotations

from pathlib import Path

import yaml

from .schema import Entry, RelationKind, Status

_FM = "---"


def parse_text(text: str) -> tuple[dict, str]:
    if not text.startswith(_FM):
        raise ValueError("entry must start with YAML frontmatter ('---')")
    _, fm, body = text.split(_FM, 2)
    data = yaml.safe_load(fm) or {}
    return data, body.lstrip("\n")


def load_entry(path: str | Path) -> Entry:
    data, body = parse_text(Path(path).read_text(encoding="utf-8"))
    data["body"] = body
    return Entry.model_validate(data)


def dump_entry(entry: Entry) -> str:
    data = entry.model_dump(mode="json", exclude={"body"}, exclude_none=True)
    return f"{_FM}\n{yaml.safe_dump(data, sort_keys=False, allow_unicode=True)}{_FM}\n\n{entry.body}"


def load_corpus(root: str | Path) -> list[Entry]:
    return [load_entry(p) for p in sorted(Path(root).rglob("*.md"))]


def validate_corpus(entries: list[Entry]) -> list[str]:
    """Return a list of human-readable problems (empty list = clean).

    Checks: unique ids, relations resolve, supersession targets exist and are
    not themselves newer. Conflict detection between facts is the bookkeeper's
    job (okf_tools.bookkeeper), not this function.
    """
    problems: list[str] = []
    ids = [e.id for e in entries]
    for i in {i for i in ids if ids.count(i) > 1}:
        problems.append(f"duplicate id: {i}")
    by_id = {e.id: e for e in entries}
    for e in entries:
        for r in e.relations:
            if r.target not in by_id:
                problems.append(f"{e.id}: relation {r.kind.value} -> unknown id {r.target}")
            elif r.kind == RelationKind.supersedes:
                old = by_id[r.target]
                if old.entity != e.entity:
                    problems.append(f"{e.id}: supersedes {old.id} but entities differ")
                if old.type != e.type:
                    problems.append(f"{e.id}: supersedes {old.id} but types differ")
                if old.status == Status.approved and old.effective_to is None \
                        and e.status == Status.approved:
                    problems.append(
                        f"{e.id}: supersedes {old.id} which is still open-ended (effective_to unset)")
    return problems
