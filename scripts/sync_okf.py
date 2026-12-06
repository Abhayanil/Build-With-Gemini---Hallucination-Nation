"""Keep the voice agent's knowledge in step with the OKF knowledge base.

`okf-poc/kb` is the source of truth for every entry it holds. This script writes each of
those entries into `knowledge/entries/<category>/<id>.md`, in the format the agent loads,
and removes generated files whose OKF entry is gone. Entries written by hand (no
`generated_from` key) are never touched.

The output does not depend on today's date: every OKF entry is written with its effective
window, and the agent's search serves only the entries in force on the day it is asked.

It also writes `knowledge/compiled/facts.json`: the same OKF facts as typed values with
each entry's version and effective window. Code that must decide something exactly (for
example, whether a device is still under warranty) reads its numbers from there, never
from the prose.

Usage:
  uv run python scripts/sync_okf.py           # write the changes
  uv run python scripts/sync_okf.py --check   # change nothing; exit 1 if anything differs
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
# Runnable without installed packages: the agent lives in src/, the OKF model in okf-poc/.
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "okf-poc"))

from okf import Entry, load_entry, validate_corpus

from voice_agent.clock import local_today
from voice_agent.kb.entries import render_entry

OKF_KB = ROOT / "okf-poc" / "kb"
KNOWLEDGE = ROOT / "knowledge"
# Relative to the knowledge directory. Read by voice_agent/workflows/facts.py.
FACTS_FILE = Path("compiled") / "facts.json"

# OKF status -> agent status. Superseded and deprecated entries are never served.
STATUS = {
    "draft": "draft",
    "approved": "approved",
    "superseded": "retired",
    "deprecated": "retired",
}
CATEGORY = {"product_spec": "product", "warranty": "policy", "troubleshooting": "troubleshooting"}


def category(entry: Entry) -> str:
    """The agent's category, which is also the folder the entry file goes in."""
    if entry.type.value == "pricing_scheme":
        return "scheme" if entry.fact("scheme_name") is not None else "pricing"
    return CATEGORY[entry.type.value]


def _fact_line(key: str, value: object, unit: str | None, provenance: str) -> str:
    shown = str(value).lower() if isinstance(value, bool) else str(value)
    line = f"- {key.replace('_', ' ')} ({key}): {shown}"
    if unit:
        line += f" {unit}"
    return line + (" [inferred]" if provenance == "inferred" else "")


def render(entry: Entry, okf_path: str) -> str:
    """The agent entry file for one OKF entry. Pure: the same input gives the same text."""
    source_ref = entry.source.doc + (f"#{entry.source.section}" if entry.source.section else "")
    if entry.source.page:
        source_ref += f" (page {entry.source.page})"
    meta: dict[str, object] = {
        "id": entry.id,
        "title": entry.title,
        "version": f"{entry.version}.0.0",
        "status": STATUS[entry.status.value],
        "language": entry.languages[0] if entry.languages else "en",
        "category": category(entry),
        "source_type": "document",
        "source_ref": source_ref,
        "tags": ["okf", entry.type.value, entry.entity],
        "owner": entry.owner,
    }
    if entry.approved_by:
        meta["approved_by"] = entry.approved_by
    # The day it was approved, once the approval step has recorded it; else its first day.
    meta["updated"] = (entry.approved_on or entry.effective_from).isoformat()
    meta["effective_from"] = entry.effective_from.isoformat()
    if entry.effective_to:
        meta["effective_to"] = entry.effective_to.isoformat()
    # Typed values for the index: code and the answer check read these, not the prose.
    if entry.facts:
        meta["facts"] = {fact.key: fact.value for fact in entry.facts}
    if units := {fact.key: fact.unit for fact in entry.facts if fact.unit}:
        meta["fact_units"] = units
    # Marks the file as generated: edit the OKF entry, not this file.
    meta["generated_from"] = okf_path

    prose = entry.body.strip()
    heading = f"# {entry.title}"
    if prose.startswith(heading + "\n"):  # the agent's chunker adds the title itself
        prose = prose[len(heading) :].strip()

    facts = [
        _fact_line(fact.key, fact.value, fact.unit, fact.provenance.value) for fact in entry.facts
    ]
    facts.append(f"- valid from: {entry.effective_from.isoformat()}")
    if entry.effective_to:
        facts.append(f"- valid until: {entry.effective_to.isoformat()}")
    section = "## Facts (quote these values exactly)\n\n" + "\n".join(facts)
    # First line of the entry, so every question naming the device or programme can match it.
    about = f"About: {entry.entity}"
    return render_entry(meta, "\n\n".join(part for part in (about, prose, section) if part))


def facts_record(entry: Entry) -> dict[str, object]:
    """One entry's facts as typed values, for code that decides rather than speaks."""
    return {
        "entry_id": entry.id,
        "version": f"{entry.version}.0.0",  # the version the agent cites, as in `render`
        "title": entry.title,
        "type": entry.type.value,
        "entity": entry.entity,
        "status": STATUS[entry.status.value],
        "effective_from": entry.effective_from.isoformat(),
        "effective_to": entry.effective_to.isoformat() if entry.effective_to else None,
        "facts": {fact.key: fact.value for fact in entry.facts},
    }


def render_facts(entries: list[Entry]) -> str:
    """The text of facts.json. Sorted by id, so the same entries always give the same file."""
    records = [facts_record(entry) for entry in sorted(entries, key=lambda entry: entry.id)]
    return json.dumps(records, indent=2, ensure_ascii=False) + "\n"


def next_boundary(entries: list[Entry], today: date) -> tuple[date, list[str]] | None:
    """The first day after `today` on which the served entries change, and the ids involved.

    An approved entry starts being served on `effective_from` and stops the day after
    `effective_to`. The agent's index filters by date at query time, so nothing has to be
    rebuilt on that day; this is for people, and for checking that a change is coming.
    """
    days: dict[date, list[str]] = {}
    for entry in entries:
        if entry.status.value != "approved":
            continue
        if entry.effective_from > today:
            days.setdefault(entry.effective_from, []).append(entry.id)
        if entry.effective_to and entry.effective_to >= today:
            days.setdefault(entry.effective_to + timedelta(days=1), []).append(entry.id)
    if not days:
        return None
    day = min(days)
    return day, sorted(set(days[day]))


def _generated_from(file: Path) -> str | None:
    """The OKF path a generated agent entry came from, or None for a hand-written one."""
    text = file.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return None
    try:
        meta = yaml.safe_load(text.split("---", 2)[1])
    except (yaml.YAMLError, IndexError):
        return None
    value = meta.get("generated_from") if isinstance(meta, dict) else None
    return str(value) if value else None


def plan(okf_kb: Path, knowledge: Path) -> tuple[dict[Path, str], list[Path], list[str]]:
    """Work out the sync: (files to write, generated files to delete, problems).

    Problems block the sync: an invalid OKF knowledge base, or an OKF id that a
    hand-written agent entry already uses.
    """
    root = okf_kb.parent.parent
    entries: list[tuple[Path, Entry]] = []
    problems: list[str] = []
    for file in sorted(okf_kb.rglob("*.md")):
        try:
            entries.append((file, load_entry(file)))
        except (ValueError, yaml.YAMLError) as exc:  # report every bad file
            problems.append(f"{file.relative_to(root)}: {' '.join(str(exc).split())}")
    problems += validate_corpus([entry for _, entry in entries])

    entries_dir = knowledge / "entries"
    existing = sorted(entries_dir.rglob("*.md")) if entries_dir.exists() else []
    generated = {file for file in existing if _generated_from(file)}
    hand_written = {file.stem: file for file in existing if file not in generated}

    wanted: dict[Path, str] = {
        knowledge / FACTS_FILE: render_facts([entry for _, entry in entries])
    }
    for file, entry in entries:
        if entry.id in hand_written:
            problems.append(
                f"{entry.id}: a hand-written entry already uses this id "
                f"({hand_written[entry.id].relative_to(knowledge.parent)}); delete or rename it"
            )
            continue
        target = entries_dir / category(entry) / f"{entry.id}.md"
        wanted[target] = render(entry, file.relative_to(root).as_posix())

    writes = {
        target: text
        for target, text in wanted.items()
        if not target.exists() or target.read_text(encoding="utf-8") != text
    }
    deletes = sorted(generated - set(wanted))
    return writes, deletes, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--okf-kb", type=Path, default=OKF_KB)
    parser.add_argument("--knowledge", type=Path, default=KNOWLEDGE)
    parser.add_argument("--check", action="store_true", help="report differences, change nothing")
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        default=None,
        help="report the next served-entry change after this day (default: today in India)",
    )
    args = parser.parse_args(argv)

    writes, deletes, problems = plan(args.okf_kb, args.knowledge)
    base = args.knowledge.parent
    for problem in problems:
        print(f"ERROR {problem}")
    if problems:
        return 1

    # The knowledge base is valid here, so every file loads.
    okf_entries = [load_entry(file) for file in sorted(args.okf_kb.rglob("*.md"))]
    boundary = next_boundary(okf_entries, args.today or local_today())
    if boundary:
        day, ids = boundary
        print(f"Next change in what is served: {day.isoformat()} ({', '.join(ids)})")

    for target in writes:
        print(f"{'differs' if target.exists() else 'missing'}: {target.relative_to(base)}")
    for target in deletes:
        print(f"no OKF entry: {target.relative_to(base)}")
    total = len(writes) + len(deletes)

    if args.check:
        if total:
            print(f"{total} file(s) out of step with the OKF knowledge base.")
            print("Run: uv run python scripts/sync_okf.py")
            return 1
        print("OK the agent's knowledge matches the OKF knowledge base")
        return 0

    for target, text in writes.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for target in deletes:
        target.unlink()
    if total:
        print(f"Synced: {len(writes)} written, {len(deletes)} removed.")
        print("Rebuild the search index: uv run python scripts/build_index.py")
    else:
        print("OK already in step")
    return 0


if __name__ == "__main__":
    sys.exit(main())
