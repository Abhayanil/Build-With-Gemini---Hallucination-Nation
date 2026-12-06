"""Load and validate knowledge entries (Markdown files with YAML front matter)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import ValidationError

from voice_agent.contracts import EntryStatus, KnowledgeEntry

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")


class EntryError(ValueError):
    """An entry file that cannot be parsed into a KnowledgeEntry."""


def render_entry(meta: dict[str, object], body: str) -> str:
    """Serialise front matter and body into the entry file format."""
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{front}\n---\n\n{body.strip()}\n"


def parse_entry(file: Path, *, root: Path) -> KnowledgeEntry:
    """Parse one entry file. `root` is the directory that `path` is made relative to."""
    match = _FRONT_MATTER.match(file.read_text(encoding="utf-8"))
    if not match:
        raise EntryError("missing YAML front matter delimited by '---' lines")
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise EntryError(f"invalid YAML front matter: {' '.join(str(exc).split())}") from exc
    if not isinstance(meta, dict):
        raise EntryError("front matter must be a YAML mapping")

    # YAML turns `updated: 2026-11-20` into a date and `version: 2` into a number.
    for key in ("updated", "version", "effective_from", "effective_to"):
        if key in meta and meta[key] is not None:
            meta[key] = str(meta[key])
    try:
        return KnowledgeEntry(
            **{**meta, "body": match.group(2).strip(), "path": _relative(file, root)}
        )
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise EntryError(problems) from exc


def load_entries(knowledge_dir: Path) -> tuple[list[KnowledgeEntry], list[str]]:
    """Load every entry under `knowledge_dir/entries`.

    Returns the valid entries and a list of human-readable errors, each starting
    with the offending file path. An entry that has any error is not returned.
    """
    entries_dir = knowledge_dir / "entries"
    root = knowledge_dir.parent
    entries: list[KnowledgeEntry] = []
    errors: list[str] = []
    seen: dict[str, str] = {}

    for file in sorted(entries_dir.rglob("*.md")):
        shown = _relative(file, root)
        try:
            entry = parse_entry(file, root=root)
        except EntryError as exc:
            errors.append(f"{shown}: {exc}")
            continue

        problems = _rule_violations(entry, file, entries_dir)
        if entry.id in seen:
            problems.append(f"duplicate id '{entry.id}' (also used by {seen[entry.id]})")
        else:
            seen[entry.id] = shown
        if problems:
            errors.extend(f"{shown}: {problem}" for problem in problems)
        else:
            entries.append(entry)

    return entries, errors


def approved(entries: list[KnowledgeEntry]) -> list[KnowledgeEntry]:
    return [entry for entry in entries if entry.status is EntryStatus.APPROVED]


def _rule_violations(entry: KnowledgeEntry, file: Path, entries_dir: Path) -> list[str]:
    problems: list[str] = []
    if entry.id != file.stem:
        problems.append(f"id '{entry.id}' must equal the file name '{file.stem}'")
    if not _VERSION.match(entry.version):
        problems.append(f"version '{entry.version}' must look like MAJOR.MINOR.PATCH, e.g. 1.2.0")
    if entry.status is EntryStatus.APPROVED and not (entry.approved_by or "").strip():
        problems.append("approved_by is required when status is approved")
    folder = file.parent.name if file.parent != entries_dir else ""
    if entry.category != folder:
        problems.append(
            f"category '{entry.category}' must match the folder: "
            f"expected entries/{entry.category}/{file.name}"
        )
    if not entry.title.strip():
        problems.append("title must not be empty")
    if not entry.body:
        problems.append("body must not be empty")
    return problems


def _relative(file: Path, root: Path) -> str:
    try:
        return file.relative_to(root).as_posix()
    except ValueError:
        return file.as_posix()
