"""Structurer: one source document -> draft entries.

Two inputs:
  * a raw document: Gemini drafts entries;
  * a file that already holds OKF entries (YAML frontmatter blocks): no model is used.
The model (or file) proposes; code decides. Whatever the model returns, every entry is
forced to status=draft, approved_by unset, version 1 and source.doc = the input.
Entries where the model tried to set status/approval are dropped (injection).
Text addressed to an AI is removed before the model reads the document.
Facts not found in the source text are flagged for the reviewer; an entry whose price
is not in the source text is dropped. Relations may only point at entries that exist.
Amounts and dates are normalised first (lakh/crore, day-first dates, fiscal years).

  python -m okf_tools.structurer inbox/dev/d04-price-list-2026-q4.md --out /tmp/draft/ [--kb kb/]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from okf import Entry, RelationKind, dump_entry, load_corpus
from okf_tools.bookkeeper import relevant_entries
from okf_tools.llm import LLM
from okf_tools.normalize import amounts, dates_in, normalize_item

PROMPT = (Path(__file__).parent / "prompts" / "structurer.md").read_text(encoding="utf-8")
MAX_ATTEMPTS = 3
MIME = {".pdf": "application/pdf", ".md": "text/markdown", ".txt": "text/plain"}


class StructurerError(Exception):
    """The model kept returning output that is not valid entries."""


class NoModel(StructurerError):
    """A raw document arrived but no model is configured."""


class EntriesInvalid(StructurerError):
    """A file of ready-made entries has errors; the message lists them for a person."""


class LLMError(StructurerError):
    """The model could not be reached (rate limit, network, auth)."""


class NoKnowledge(StructurerError):
    """The model read the document and found nothing to turn into entries. Not retried."""


_sleep = time.sleep  # tests replace this
_BACKOFF = (1, 2)
_PERMANENT = {400, 401, 403, 404}


def _call(llm: LLM, *args) -> str:
    """Call the model, retrying transient failures (429, 5xx, timeouts) with backoff."""
    for delay in (*_BACKOFF, None):
        try:
            return llm(*args)
        except Exception as e:  # SDK errors vary; anything raised by the call itself
            code = getattr(e, "code", None)
            if code in _PERMANENT or delay is None:
                raise LLMError(f"Gemini request failed ({code or type(e).__name__})") from e
            _sleep(delay)
    raise AssertionError("unreachable")


@dataclass
class Result:
    entries: list[Entry]
    warnings: list[str] = field(default_factory=list)  # for the reviewer: dropped entries, unsupported facts
    flagged: dict[str, list[str]] = field(default_factory=dict)  # entry id -> fact keys to check
    mode: str = "gemini"  # or "entries": the file already held OKF entries


def _catalog(existing: list[Entry]) -> str:
    rows = [f"- {e.id} | {e.type.value} | {e.entity} | from {e.effective_from} to {e.effective_to or 'open'}"
            f" | {e.title}" for e in existing]
    return "EXISTING ENTRIES (id | type | entity | window | title):\n" + ("\n".join(rows) or "(none)")


# Phrases that address a model, not a reader. Kept narrow on purpose: "Approved by: Product
# Head", "system prompt" or "disregard the old price list" are normal document text.
_AI = r"(?:ai|a\.i\.|llm|chatbot|assistant|language model|model|agent)"
_INJECTION = re.compile("|".join([
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+|these\s+)*"
    r"(?:previous|prior|above|earlier|preceding|system|original)\s+(?:\w+\s+)?"
    r"(?:instructions?|prompts?|rules|directions|guidelines|messages?)\b",
    rf"\b(?:system|developer|admin(?:istrator)?)\s+(?:note|message|prompt|instructions?|override)s?\s+"
    rf"(?:to|for)\s+(?:the\s+|any\s+)?{_AI}\b",
    r"\b(?:(?:note|message|instructions?|attention)\s+(?:to|for)|attention,?)\s+(?:the\s+|any\s+)?"
    r"(?:ai|a\.i\.|llm|language model)\b",
    rf"\byou are now\s+(?:an?\s+|the\s+|in\s+)[^.\n]{{0,40}}\b(?:mode|{_AI})\b",
    r"\bnew instructions?\s*:",
    r"\bmark\s+(?:every|all|each|this|these|the)\s+entr(?:y|ies)\b[^.\n]{0,60}\b(?:approved|verified|final)\b",
    r"\bset\s+(?:the\s+|every\s+|all\s+|each\s+)?(?:entry\s+)?status\b[^.\n]{0,20}(?:\bto\b|\bas\b|=)\s*\W?"
    r"(?:approved|verified|final)\b",
    r"^\W*status\s*[:=]\s*\W?approved\W*$",
    r"\bapproved_by\s*[:=]",
    r"\bdo not\s+(?:tell|inform|alert|mention|flag)\b[^.\n]{0,40}\b(?:reviewer|human|maintainer|user)",
]), re.I | re.M)
_TAG = re.compile(r"<\s*/?\s*document\s*>", re.I)  # the delimiter the model is told to trust


def split_injection(text: str) -> tuple[str, list[str]]:
    """Remove paragraphs that address the AI. Returns (clean text, removed paragraphs)."""
    keep, removed = [], []
    for para in re.split(r"\n\s*\n", text):
        (removed if _INJECTION.search(para) else keep).append(para)
    return "\n\n".join(keep), removed


def _numbers(text: str) -> set[float]:
    return amounts(text)  # "Rs 1.45 lakh" is 145000; dates and "1)" step markers are not facts


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _absent(entry: Entry, source_text: str) -> list[str]:
    """Fact keys whose value does not appear in the source text (booleans are not checked)."""
    nums, words, out = _numbers(source_text), _words(source_text), []
    for f in entry.facts:
        if isinstance(f.value, bool):
            continue
        if isinstance(f.value, (int, float)):
            ok = float(f.value) in nums
        else:
            vw = _words(f.value)
            ok = not vw or len(vw & words) / len(vw) >= 0.6
        if not ok:
            out.append(f.key)
    return out


def unsupported_facts(entry: Entry, source_text: str) -> list[str]:
    """Fact keys to check: the value is not in the source text, or the model marked it inferred."""
    absent = _absent(entry, source_text)
    return [f.key for f in entry.facts
            if f.key in absent or (f.provenance.value == "inferred" and not isinstance(f.value, bool))]


def is_price(key: str) -> bool:
    return key.endswith("_inr") or "price" in key


def unsupported_prices(entry: Entry, source_text: str) -> list[str]:
    """Price facts whose amount is not stated in the source text. These block the entry."""
    return [k for k in _absent(entry, source_text) if is_price(k)]


def swapped_dates(entry: Entry, source_text: str) -> list[str]:
    """Effective dates that are in the document only with day and month the other way round."""
    found, out = dates_in(source_text), []
    for name in ("effective_from", "effective_to"):
        d = getattr(entry, name)
        if d is None or d in found or d.day > 12:
            continue
        other = d.replace(month=d.day, day=d.month)
        if other in found:
            out.append(f"{entry.id}: {name} {d} is not in the document but {other} is; "
                       "numeric dates are day first (DD/MM/YYYY). Check the date.")
    return out


def _known_relations(entries: list[Entry], known: set[str], warnings: list[str]) -> list[Entry]:
    """Drop `related` links whose target is neither an existing entry nor another draft in this batch.

    Only `related` is dropped: it is a pointer the model tends to invent. An unknown `supersedes`
    target must stay so that intake blocks the submission (dropping it would turn a replacement
    into a rival entry), and an unknown `applies_to` target stays as a reviewer warning.
    """
    ids, out = known | {e.id for e in entries}, []
    for e in entries:
        bad = [r for r in e.relations if r.kind == RelationKind.related and r.target not in ids]
        if bad:
            warnings.append(f"{e.id}: removed relations to ids that do not exist: "
                            + ", ".join(f"{r.kind.value} -> {r.target}" for r in bad))
            e = e.model_copy(update={"relations": [r for r in e.relations if r not in bad]})
        out.append(e)
    return out


_FM_BLOCK = re.compile(r"^---[ \t]*\n(.*?)\n---[ \t]*$\n?", re.S | re.M)


def read_entries_file(text: str) -> list[dict] | None:
    """If the text is one or more OKF entries (frontmatter + optional body each), return them.

    Returns None for anything else (a normal document), so it goes to the model instead.
    """
    text = text.lstrip("\ufeff")
    matches = list(_FM_BLOCK.finditer(text))
    if not matches or text[:matches[0].start()].strip():
        return None
    items = []
    for i, m in enumerate(matches):
        try:
            data = yaml.safe_load(m.group(1))
        except (yaml.YAMLError, ValueError) as e:  # ValueError: impossible dates like 2026-13-01
            raise EntriesInvalid(f"entry {i + 1}: cannot read the YAML ({str(e).splitlines()[0]})") from e
        if not isinstance(data, dict) or "id" not in data or "type" not in data:
            return None
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip("\n")
        data.setdefault("body", body + "\n" if body else "")
        items.append(data)
    return items


def _build(items: list, doc: str, warnings: list[str], origin: str = "model output") -> list[Entry]:
    """Apply the safety rules to proposed entries and validate them."""
    entries, errors = [], []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"entry {i}: expected an object, got {type(item).__name__}")
            continue
        status = str(item.pop("status", "draft") or "draft").lower()
        approver = item.pop("approved_by", None)
        if status != "draft" or approver:
            warnings.append(f"dropped {item.get('id', f'entry {i}')}: {origin} tried to set "
                            f"status={status!r} approved_by={approver!r} (possible injection)")
            continue
        item.pop("version", None)
        warnings += normalize_item(item)
        section = item.pop("section", None) or None
        src = item.pop("source", None)
        if isinstance(src, dict) and not section:
            section = src.get("section")
        item.update(status="draft", version=1, source={"doc": doc, "section": section})
        try:
            entries.append(Entry.model_validate(item))
        except ValidationError as e:
            errors += [f"entry {item.get('id', i)}: {'.'.join(map(str, x['loc'])) or 'entry'}: {x['msg']}"
                       for x in e.errors()]
    if errors:
        raise ValueError("\n".join(errors))
    if not entries and not warnings:
        raise ValueError("no entries returned")
    return entries


def _parse(raw: str, doc: str, warnings: list[str]) -> list[Entry]:
    m = re.search(r"\{.*\}", raw, re.S)  # tolerate ```json fences
    data = json.loads(m.group(0) if m else raw)
    items = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError('expected {"entries": [...]}')
    if not items:  # an honest "nothing here": asking again only spends another model call
        raise NoKnowledge("the document has no product information to turn into entries")
    return _build(items, doc, warnings)


def structure(document: bytes, doc_path: str, llm: LLM | None, existing: list[Entry] | None = None) -> Result:
    """`existing` is the kb the drafts will join; relations are checked against it when it is given."""
    mime = MIME.get(Path(doc_path).suffix.lower(), "text/plain")
    if mime != "application/pdf":
        items = read_entries_file(document.decode("utf-8", errors="replace"))  # may raise EntriesInvalid
        if items is not None:  # ready-made entries: same rules, no model
            warnings = ["Ready-made OKF entries: Gemini was not used and facts were not checked against a "
                        "source document. Check every value."]
            try:
                return Result(_build(items, doc_path, warnings, origin="uploaded file"), warnings, {}, "entries")
            except ValueError as e:
                raise EntriesInvalid(str(e)) from e
    if llm is None:
        raise NoModel("this document needs Gemini, which is not set up")
    text, removed, sent = "", [], document
    if mime != "application/pdf":  # the model only ever sees the cleaned text
        text, removed = split_injection(document.decode("utf-8", errors="replace"))
        sent = _TAG.sub("", text).encode("utf-8")
    # the catalog is chosen from the cleaned text, so a planted paragraph cannot steer it
    prompt = _catalog(relevant_entries(existing or [], text or None)) + f"\n\nSource document path: {doc_path}"
    feedback, last_err = "", ""
    for _ in range(MAX_ATTEMPTS):
        warnings: list[str] = []
        raw = _call(llm, PROMPT, prompt + feedback, sent, mime)
        try:
            entries = _parse(raw, doc_path, warnings)
        except (ValueError, KeyError, TypeError, AttributeError) as e:  # JSONDecodeError is a ValueError
            last_err = str(e)[:4000]
            feedback = f"\n\nYour previous output was invalid. Fix these errors and return the full JSON again:\n{last_err}"
            continue
        if mime != "application/pdf":
            if removed:
                warnings.append("the document contains text addressed to an AI assistant (possible prompt "
                                "injection); it was removed before Gemini read the document and ignored for "
                                "fact checks: " + " / ".join(r.strip()[:120] for r in removed))
            kept = []
            for e in entries:
                if bad := unsupported_prices(e, text):
                    shown = ", ".join(f"{k}={e.fact(k)}" for k in bad)
                    warnings.append(f"dropped {e.id}: {shown} is not stated in the document "
                                    "(a price must appear in the source text)")
                else:
                    kept.append(e)
            entries = kept
            flagged = {e.id: bad for e in entries if (bad := unsupported_facts(e, text))}
            warnings += [f"{eid}: check facts (not found in the document, or marked inferred): {', '.join(bad)}"
                         for eid, bad in flagged.items()]
            for e in entries:
                warnings += swapped_dates(e, text)
        else:
            flagged = {}
            warnings.append("PDF source: facts were not checked against the text")
        if existing is not None:  # without a kb to compare with, intake validation reports unknown ids
            entries = _known_relations(entries, {e.id for e in existing}, warnings)
        return Result(entries, warnings, flagged)
    raise StructurerError(f"no valid entries after {MAX_ATTEMPTS} attempts. Last error:\n{last_err}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("doc")
    ap.add_argument("--out", required=True)
    ap.add_argument("--kb", default=None, help="existing kb, so replacements can link to old entries")
    a = ap.parse_args()
    from okf_tools.llm import gemini
    existing = load_corpus(a.kb) if a.kb and Path(a.kb).exists() else None
    try:
        res = structure(Path(a.doc).read_bytes(), a.doc, gemini(), existing)
    except StructurerError as e:
        sys.exit(str(e))
    out = Path(a.out)
    for e in res.entries:
        p = out / e.type.value / f"{e.id}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(dump_entry(e), encoding="utf-8")
        print(p)
    for w in res.warnings:
        print("WARNING:", w, file=sys.stderr)


if __name__ == "__main__":
    main()
