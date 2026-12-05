"""Deliberately naive keyword baseline. NOT the product: it only proves the eval harness
works and sets a floor the real search must beat (it cannot do Hindi or Devanagari)."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from okf import eligible, load_corpus

_STOP = {"the", "of", "is", "what", "a", "an", "on", "for", "does", "have", "how", "do", "i", "it", "to"}


def _tok(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9\-]+", s.lower()) if t not in _STOP}


def search(query: str, lang: str | None, as_of: date, kb_dir: str | Path, limit: int = 5):
    q = _tok(query)
    hits = []
    for e in load_corpus(kb_dir):
        if not eligible(e, as_of):
            continue
        doc = _tok(" ".join([e.title, e.entity, e.type.value, e.body]))
        overlap = len(q & doc)
        if overlap:
            hits.append({"entry_id": e.id, "score": min(1.0, overlap / max(len(q), 1)),
                         "title": e.title, "version": e.version, "status": e.status.value,
                         "source": e.source.doc, "facts": {f.key: f.value for f in e.facts}})
    return sorted(hits, key=lambda h: -h["score"])[:limit]
