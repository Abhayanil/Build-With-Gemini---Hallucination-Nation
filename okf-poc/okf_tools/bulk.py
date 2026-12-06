"""Bulk upload: several documents checked together and submitted as one pull request.

The documents are processed in the order given. Each one is checked against the knowledge
base as it would be once the documents before it are merged, so a price list and the list
that replaces it can be uploaded in one go. The result is a single Intake, which the rest
of the pipeline (pull request text, GitHub) handles like any other.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from okf_tools.intake import SUBMITTED, Intake, run_intake, safe_name
from okf_tools.llm import LLM

MAX_DOCUMENTS = 10


class BulkError(ValueError):
    """The batch itself is wrong (too many files, or two with the same name)."""


class DocumentError(Exception):
    """One document failed; `cause` is what run_intake raised for it."""

    def __init__(self, filename: str, cause: Exception) -> None:
        super().__init__(f"{filename}: {cause}")
        self.filename, self.cause = filename, cause


def combine(parts: list[Intake]) -> Intake:
    """One Intake for the whole batch. `parts` are in the order they were processed."""
    if len(parts) == 1:
        return parts[0]
    drafts: dict[str, object] = {}
    updates: dict[str, tuple] = {}
    files: dict[str, bytes] = {}
    for it in parts:
        for old, new in it.updates:
            if new.id in drafts:
                drafts[new.id] = new  # a later document changed a draft from this batch
            else:
                updates[new.id] = (updates[new.id][0] if new.id in updates else old, new)
        drafts |= {d.id: d for d in it.drafts}
        files |= it.files
    names = [it.doc.rsplit("/", 1)[-1] for it in parts]
    unique = lambda rows: list(dict.fromkeys(rows))  # noqa: E731  keeps order
    return Intake(
        doc=f"{SUBMITTED}/{len(parts)} documents: {', '.join(names)}",
        drafts=list(drafts.values()), updates=list(updates.values()),
        conflicts=unique([c for it in parts for c in it.conflicts]),
        problems=unique([p for it in parts for p in it.problems]),
        warnings=unique([f"{name}: {w}" for it, name in zip(parts, names) for w in it.warnings]),
        flagged={k: v for it in parts for k, v in it.flagged.items()},
        mode="entries" if all(it.mode == "entries" for it in parts) else "gemini",
        files=files,
        unchanged=unique([i for it in parts for i in it.unchanged]),
        revisions={k: v for it in parts for k, v in it.revisions.items()},
        # the real knowledge base is what the first document was checked against; later ones
        # also saw this batch's own files, which are not on the base branch
        base=parts[0].base,
        touches=sorted({t for it in parts for t in it.touches} - set(files)))


def run_bulk(documents: list[tuple[str, bytes]], kb_dir: str | Path, llm: LLM | None) -> Intake:
    """Run intake on each (filename, content) in order and combine the results."""
    if not documents:
        raise BulkError("No documents were uploaded")
    if len(documents) > MAX_DOCUMENTS:
        raise BulkError(f"Upload at most {MAX_DOCUMENTS} documents at a time")
    names = [safe_name(name) for name, _ in documents]
    if len(set(names)) != len(names):
        raise BulkError("Two of the documents have the same file name; rename one")
    if len(documents) == 1:
        return run_intake(documents[0][1], documents[0][0], kb_dir, llm)

    parts: list[Intake] = []
    with tempfile.TemporaryDirectory(prefix="okf-bulk-") as tmp:
        overlay = Path(tmp) / "kb"  # the knowledge base as it will be after the earlier documents
        if Path(kb_dir).exists():
            shutil.copytree(kb_dir, overlay)
        for name, data in documents:
            try:
                it = run_intake(data, name, overlay, llm)
            except Exception as e:
                raise DocumentError(name, e) from e
            parts.append(it)
            for rel, content in it.files.items():
                if rel.startswith("kb/"):
                    target = overlay / rel[len("kb/"):]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
    return combine(parts)
