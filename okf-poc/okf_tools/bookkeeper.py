"""Bookkeeper: conflict detection and supersession (rules in docs/ARCHITECTURE.md).

Conflict: two entries, neither superseded nor deprecated, about the same
subject (type, entity, plus fault_code / scheme_name where present), with
overlapping effective windows, a shared fact key with different values, and no
`supersedes` relation between them in either direction.

The subject qualifier is needed because one device has many fault codes
(and possibly several schemes); those entries are not rivals.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from itertools import combinations

from okf import Entry, RelationKind, Status

_INACTIVE = {Status.superseded, Status.deprecated}
_SUBJECT_KEYS = ("fault_code", "scheme_name")


@dataclass(frozen=True)
class Conflict:
    entries: tuple[str, str]
    key: str
    values: tuple[object, object]


def _subject(e: Entry) -> tuple:
    return (e.type, e.entity, *(e.fact(k) for k in _SUBJECT_KEYS))


def _supersedes(a: Entry, b: Entry) -> bool:
    return any(r.kind == RelationKind.supersedes and r.target == b.id for r in a.relations)


def _overlap(a: Entry, b: Entry) -> bool:
    a_to = a.effective_to or date.max
    b_to = b.effective_to or date.max
    return a.effective_from <= b_to and b.effective_from <= a_to


def find_conflicts(entries: list[Entry]) -> list[Conflict]:
    active = [e for e in entries if e.status not in _INACTIVE]
    out: list[Conflict] = []
    for a, b in combinations(active, 2):
        if _subject(a) != _subject(b) or not _overlap(a, b):
            continue
        if _supersedes(a, b) or _supersedes(b, a):
            continue
        b_facts = {f.key: f.value for f in b.facts}
        for f in a.facts:
            if f.key in b_facts and b_facts[f.key] != f.value:
                out.append(Conflict((a.id, b.id), f.key, (f.value, b_facts[f.key])))
    return out


def apply_supersession(entries: list[Entry], sources: set[str] | None = None) -> list[Entry]:
    """Return new entries with supersession applied; inputs are not mutated.

    `sources`: only apply the `supersedes` links of these entry ids (None = all). The approval
    step passes the ids being approved, so a draft never ends an approved entry on its own.
    """
    by_id = {e.id: e for e in entries}
    for new in entries:
        if sources is not None and new.id not in sources:
            continue
        for r in new.relations:
            if r.kind != RelationKind.supersedes or r.target not in by_id:
                continue
            old = by_id[r.target]
            if new.effective_from > old.effective_from:  # time-based replacement
                end = new.effective_from - timedelta(days=1)
                if old.effective_to is None or old.effective_to > end:
                    by_id[old.id] = old.model_copy(update={"effective_to": end})
            else:  # correction
                by_id[old.id] = old.model_copy(update={"status": Status.superseded})
    return [by_id[e.id] for e in entries]
