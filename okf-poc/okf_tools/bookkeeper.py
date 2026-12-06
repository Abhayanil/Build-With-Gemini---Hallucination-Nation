"""Bookkeeper: conflict detection and supersession (rules in docs/ARCHITECTURE.md).

Conflict: two entries, neither superseded nor deprecated, about the same
subject (type, entity, plus fault_code / scheme_name where present), with
overlapping effective windows, a shared fact key with different values, and no
`supersedes` relation between them in either direction.

The subject qualifier is needed because one device has many fault codes
(and possibly several schemes); those entries are not rivals.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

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


def find_conflicts(entries: list[Entry], only: set[str] | None = None) -> list[Conflict]:
    """Conflicts in the corpus; with `only`, just those involving one of these entry ids.

    Entries are grouped by subject first and each group is swept in date order, so the cost
    grows with the size of a subject's history, not with the square of the whole corpus.
    """
    groups: dict[tuple, list[tuple[int, Entry]]] = defaultdict(list)
    for i, e in enumerate(entries):
        if e.status not in _INACTIVE:
            groups[_subject(e)].append((i, e))
    found: list[tuple[int, int, Conflict]] = []
    for group in groups.values():
        if len(group) < 2 or (only is not None and not any(e.id in only for _, e in group)):
            continue
        group.sort(key=lambda x: (x[1].effective_from, x[0]))
        for n, (i, a) in enumerate(group):
            a_to = a.effective_to or date.max
            for j, b in group[n + 1:]:
                if b.effective_from > a_to:
                    break  # sorted by start date: nothing later overlaps a
                if only is not None and a.id not in only and b.id not in only:
                    continue
                first, second = (a, b) if i < j else (b, a)  # report in corpus order
                if _supersedes(a, b) or _supersedes(b, a):
                    continue
                other = {f.key: f.value for f in second.facts}
                found += [(min(i, j), max(i, j), Conflict((first.id, second.id), f.key, (f.value, other[f.key])))
                          for f in first.facts if f.key in other and other[f.key] != f.value]
    found.sort(key=lambda x: x[:2])
    return [c for _, _, c in found]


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


CATALOG_LIMIT = 40  # rows of existing entries shown to the structurer model


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def relevant_entries(existing: list[Entry], text: str | None, limit: int = CATALOG_LIMIT) -> list[Entry]:
    """The existing entries worth showing the structurer for one document (keeps the prompt small).

    A knowledge base of up to `limit` entries is returned whole. Above that: the entries whose
    product (entity) or id the document names, ignoring case, spaces and punctuation. Current
    entries come first, newest first, capped at `limit`. With no text (a PDF) or no match, the
    newest current entries are returned, so the prompt stays bounded either way.
    """
    if len(existing) <= limit:
        return list(existing)
    doc = _squash(text or "")
    hits = [e for e in existing if doc and (_squash(e.entity) in doc or _squash(e.id) in doc)]
    pool = hits or existing
    ranked = sorted(pool, key=lambda e: (e.status in _INACTIVE, e.effective_to is not None,
                                         -e.effective_from.toordinal(), e.id))
    keep = {e.id for e in ranked[:limit]}
    return [e for e in pool if e.id in keep]  # corpus order, so the prompt is stable
