"""Read/write entries and check corpus-level integrity."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Issue:
    entry: str  # id of the entry the message is about
    message: str
    warning: bool = False  # a warning is shown to the reviewer but does not block


def corpus_issues(entries: list[Entry]) -> list[Issue]:
    """Corpus-level checks, in plain words: unique ids, links resolve, replacements make sense.

    A link to an entry that does not exist blocks, except `applies_to`: a scheme may name a
    product whose spec has not been added yet, so that is only a warning.
    Conflict detection between facts is the bookkeeper's job (okf_tools.bookkeeper).
    """
    out: list[Issue] = []
    for i, n in Counter(e.id for e in entries).items():
        if n > 1:
            out.append(Issue(i, f"duplicate id: {i} is used by {n} entries. Every entry needs its own id."))
    by_id = {e.id: e for e in entries}
    for e in entries:
        for r in e.relations:
            old = by_id.get(r.target)
            if old is None and r.kind == RelationKind.applies_to:
                out.append(Issue(e.id, f"{e.id} says it applies to {r.target}, which is not in the knowledge "
                                       f"base yet. The link is kept; add that entry or correct the id.", True))
            elif old is None:
                what = "replaces" if r.kind == RelationKind.supersedes else "is related to"
                out.append(Issue(e.id, f"{e.id} says it {what} {r.target}, but there is no entry with that id. "
                                       f"Correct the id, or add that entry first."))
            elif r.kind == RelationKind.supersedes:
                if old.entity != e.entity:
                    out.append(Issue(e.id, f"{e.id} says it replaces {old.id}, but they are about different "
                                           f"products ({e.entity} and {old.entity}). An entry can only replace "
                                           f"one about the same product."))
                if old.type != e.type:
                    out.append(Issue(e.id, f"{e.id} says it replaces {old.id}, but they are different kinds of "
                                           f"entry ({e.type.value} and {old.type.value})."))
                if old.status == Status.approved and old.effective_to is None \
                        and e.status == Status.approved:
                    out.append(Issue(e.id, f"{e.id} replaces {old.id}, but {old.id} is still open-ended (it has "
                                           f"no end date). Give it an end date or mark it superseded."))
    return out


def validate_corpus(entries: list[Entry]) -> list[str]:
    """Problems that block (empty list = clean). Warnings are in `corpus_warnings`."""
    return [i.message for i in corpus_issues(entries) if not i.warning]


def corpus_warnings(entries: list[Entry]) -> list[str]:
    return [i.message for i in corpus_issues(entries) if i.warning]
