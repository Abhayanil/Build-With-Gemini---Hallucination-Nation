"""Search the knowledge base for the entries that answer a question on a given day.

  search(query, lang, as_of, kb_dir, limit=5) -> list of hits (openapi/search-api.yaml)

This is a rule-based search over typed entries. It needs no model, no index and no network:
  1. Only entries that `okf.eligible` allows on `as_of` are considered.
  2. The product is found by its model name in the question ("ECG-3", "Link"), and a fault
     by its code ("E21"). A model or code that no entry has ("ECG-24") means no answer.
  3. The kind of question (price, warranty, scheme, fault) is found from a small word list
     in English, Hindi, Kannada and Tamil (search_terms.yaml). When the kind is known, only
     entries of that kind for that product are returned; if there is none, no answer.
  4. What is left is ranked by the words it shares with the question.

Limits, stated plainly: other languages work only through the word list, product names must
be written in Latin letters or spelled as letters in Devanagari ("ईसीजी-3"), and there is no
understanding of meaning beyond shared words. A hit scores below 0.35 when nothing but loose
word overlap supports it; callers treat that as "no answer".
"""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from okf import Entry, EntryType, eligible, load_corpus

_TERMS = yaml.safe_load((Path(__file__).parent / "search_terms.yaml").read_text(encoding="utf-8"))
_STOP = set(_TERMS["stopwords"])
# Longest first, so "not working" is replaced before "working".
_SURFACE = sorted(((s.lower(), canon) for canon, forms in _TERMS["synonyms"].items() for s in forms),
                  key=lambda pair: -len(pair[0]))
_KIND_WORDS: dict[str, set[str]] = {k: set(v) for k, v in _TERMS["kinds"].items()}
# English letters as Hindi spells them, so "ईसीजी" reads as "ecg".
_LETTERS = sorted(_TERMS["devanagari_letters"].items(), key=lambda pair: -len(pair[0]))
_DEVANAGARI_RUN = re.compile(r"[ऀ-ॣ॰-ॿ]+")
_DIGITS = str.maketrans("०१२३४५६७८९೦೧೨೩೪೫೬೭೮೯௦௧௨௩௪௫௬௭௮௯", "0123456789" * 3)
_TOKEN = re.compile(r"[a-z]+|\d+")


def _spelled(run: str) -> str | None:
    """The Latin letters a Devanagari run spells out, or None if it is not a spelling."""
    out, rest = [], run
    while rest:
        for name, letter in _LETTERS:
            if rest.startswith(name):
                out.append(letter)
                rest = rest[len(name):]
                break
        else:
            return None
    return "".join(out) if len(out) > 1 else None


def tokens(text: str) -> list[str]:
    """Lower-case words and numbers, with other-language words mapped to English ones."""
    text = text.lower().translate(_DIGITS)
    text = _DEVANAGARI_RUN.sub(lambda m: _spelled(m.group()) or m.group(), text)
    for surface, canon in _SURFACE:
        if surface in text:
            # Latin forms must be whole words; Indic scripts have no reliable word boundary.
            pattern = rf"(?<![a-z]){re.escape(surface)}(?![a-z])" if surface.isascii() else re.escape(surface)
            text = re.sub(pattern, f" {canon} ", text)
    return _TOKEN.findall(text)


def _contains(haystack: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def _names(parts: list[str]) -> list[list[str]]:
    """The ways a question may name something whose id has these parts.

    "vireo ecg 3" may be called "ecg 3" (a number never stands alone), "vireo link" may be
    called "link"; the brand alone ("vireo") names nothing in particular.
    """
    endings = [parts[i:] for i in range(len(parts))]
    return [name for name in endings if not (len(name) == 1 and name[0].isdigit())]


def _kind(entry: Entry) -> str:
    if entry.type == EntryType.pricing_scheme:
        return "scheme" if entry.fact("scheme_name") is not None else "price"
    return {EntryType.product_spec: "spec", EntryType.warranty: "warranty",
            EntryType.troubleshooting: "fault"}[entry.type]


def _words(entry: Entry) -> set[str]:
    facts = " ".join(f"{f.key.replace('_', ' ')} {f.value}" for f in entry.facts)
    return set(tokens(f"{entry.title} {facts} {entry.body}"))


def _hit(entry: Entry, score: float) -> dict:
    prose = [line.strip() for line in entry.body.splitlines() if line.strip() and not line.startswith("#")]
    return {"entry_id": entry.id, "score": round(min(1.0, score), 3), "title": entry.title,
            "version": entry.version, "status": entry.status.value, "source": entry.source.doc,
            "effective_from": entry.effective_from.isoformat(),
            "effective_to": entry.effective_to.isoformat() if entry.effective_to else None,
            "facts": {f.key: f.value for f in entry.facts},
            "snippet": (prose[0] if prose else entry.title)[:240]}


def entry_json(entry: Entry) -> dict:
    """The Entry shape of the API: a hit plus the fields a reader of one entry wants."""
    return {**_hit(entry, 1.0), "type": entry.type.value, "entity": entry.entity,
            "owner": entry.owner, "body": entry.body}


@lru_cache(maxsize=8)
def _corpus(kb_dir: str, stamp: tuple) -> list[Entry]:
    return load_corpus(kb_dir)


def corpus(kb_dir: str | Path) -> list[Entry]:
    """Every entry under kb_dir, re-read only when a file is added, removed or changed."""
    files = sorted(Path(kb_dir).rglob("*.md"))
    stamp = tuple((str(f), f.stat().st_mtime_ns, f.stat().st_size) for f in files)
    return _corpus(str(kb_dir), stamp)


def rank(query: str, entries: list[Entry], limit: int = 5) -> list[dict]:
    """Rank entries that are already known to be eligible. Pure."""
    q = tokens(query)
    content = [t for t in q if t not in _STOP]

    # Which product, and which fault code, does the question name?
    entity_parts = {e.entity: e.entity.split("-") for e in entries}
    named = {entity for entity, parts in entity_parts.items()
             if any(_contains(q, name) for name in _names(parts))}
    codes = {e.id: tokens(str(e.fact("fault_code"))) for e in entries if e.fact("fault_code") is not None}
    coded = {eid for eid, code in codes.items() if code and _contains(q, code)}

    # A model family or code letter followed by a number no entry has: an unknown product
    # or fault ("ECG-24", "E99"). Answering from a neighbour would be wrong.
    families = {(parts[i], parts[i + 1]) for parts in [*entity_parts.values(), *codes.values()]
                for i in range(len(parts) - 1) if parts[i].isalpha() and parts[i + 1].isdigit()}
    for a, b in zip(q, q[1:]):
        if b.isdigit() and any(a == fam for fam, _ in families) and (a, b) not in families:
            return []

    kinds = {kind for kind, words in _KIND_WORDS.items() if words & set(q)}
    if coded:
        kinds = {"fault"}
    elif "warranty" in kinds:
        kinds = {"warranty"}  # "is the battery covered under warranty" is a warranty question

    named_words = {p for entity in named for p in entity_parts[entity]}
    code_words = {t for eid in coded for t in codes[eid]}
    kind_words = set().union(*_KIND_WORDS.values())
    rest = [t for t in content if t not in named_words | code_words | kind_words and not t.isdigit()]

    hits = []
    for e in entries:
        if named and e.entity not in named:
            continue
        if kinds and _kind(e) not in kinds:
            continue
        if coded and e.id not in coded:
            continue
        words = _words(e)
        overlap = sum(t in words for t in rest) / len(rest) if rest else 0.0
        if not kinds and not overlap:
            continue  # only the product's name matches: that is not an answer
        score = 0.3 * overlap + (0.3 if named else 0.2)
        if kinds:
            score += 0.4
        elif _kind(e) == "spec":
            score += 0.05  # a question of no particular kind is most likely about the product
        hits.append((score, e))
    hits.sort(key=lambda pair: (-pair[0], pair[1].id))
    return [_hit(e, score) for score, e in hits[:limit]]


def search(query: str, lang: str | None, as_of: date, kb_dir: str | Path, limit: int = 5) -> list[dict]:
    """Hits for `query` among the entries in force on `as_of`. `lang` is accepted for the
    contract; the word list is applied whatever the language."""
    return rank(query, [e for e in corpus(kb_dir) if eligible(e, as_of)], limit)
