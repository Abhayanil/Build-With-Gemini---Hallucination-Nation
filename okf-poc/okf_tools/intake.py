"""Intake: document in, reviewable change out (structurer -> bookkeeper -> validator).

  python -m okf_tools.intake inbox/dev/d05-price-list-2027-q1.md --kb kb/ --dry-run [--out DIR]
  python -m okf_tools.intake <doc> --kb kb/          # opens a PR (needs GITHUB_TOKEN, GITHUB_REPO)
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from okf import Entry, Relation, RelationKind, corpus_issues, dump_entry, load_entry
from okf_tools.bookkeeper import Conflict, apply_supersession, find_conflicts
from okf_tools.llm import LLM
from okf_tools.structurer import StructurerError, structure


@dataclass
class Intake:
    doc: str
    drafts: list[Entry]
    updates: list[tuple[Entry, Entry]]  # (before, after) for existing entries, applied when approved
    conflicts: list[Conflict]
    problems: list[str]
    warnings: list[str]
    flagged: dict[str, list[str]] = field(default_factory=dict)  # draft id -> fact keys to check
    mode: str = "gemini"  # "entries" when the upload already held OKF entries
    files: dict[str, bytes] = field(default_factory=dict)  # path relative to the okf-poc root -> content
    unchanged: list[str] = field(default_factory=list)  # ids in the upload identical to the kb; dropped
    revisions: dict[str, str] = field(default_factory=dict)  # new -rN draft id -> id of the entry it corrects
    # git blob sha of every kb file these checks were run against (path as in `files`);
    # github_pr compares them with the base branch so an old copy cannot overwrite newer work
    base: dict[str, str] = field(default_factory=dict)
    # kb files this PR does not write but whose entries change when it is approved (see `updates`);
    # the stale-base check covers them too
    touches: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """Nothing to put in a pull request (for example every uploaded entry was unchanged)."""
        return not self.drafts and not self.updates

    @property
    def blocked(self) -> bool:
        return bool(self.problems) or self.empty


def blob_sha(content: bytes) -> str:
    """The id git gives a file with this content."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def _load_kb(kb_dir: Path) -> tuple[dict[str, tuple[str, Entry]], dict[str, str]]:
    """(entry id -> (path relative to the kb, entry), "kb/<path>" -> blob sha)."""
    out, shas = {}, {}
    if kb_dir.exists():
        for p in sorted(kb_dir.rglob("*.md")):
            e = load_entry(p)
            rel = p.relative_to(kb_dir).as_posix()
            out[e.id] = (rel, e)
            shas[f"kb/{rel}"] = blob_sha(p.read_bytes())
    return out, shas


SUBMITTED = "inbox/submitted"
_REVISION = re.compile(r"-r\d+$")


def safe_name(filename: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(filename).name).strip("-.")
    return name or "document.txt"


def _replaces(new: Entry, old_id: str) -> bool:
    return any(r.kind == RelationKind.supersedes and r.target == old_id for r in new.relations)


def _chain(entry_id: str, kb: dict[str, Entry]) -> list[Entry]:
    """The entry and its corrections so far, oldest first: x, x-r2, x-r3 (each replaces the one before)."""
    root = entry_id
    while _REVISION.search(root):  # the upload named a correction: walk back to the original
        stem = _REVISION.sub("", root)
        prev = [r.target for r in kb[root].relations if r.kind == RelationKind.supersedes
                and r.target in kb and r.target != root and _REVISION.sub("", r.target) == stem]
        if not prev:
            break
        root = prev[0]
    chain = [kb[root]]
    while True:
        nxt = [e for e in kb.values() if e.id != root and _REVISION.sub("", e.id) == root
               and e not in chain and _replaces(e, chain[-1].id)]
        if not nxt:
            return chain
        chain.append(max(nxt, key=lambda e: e.version))


def _closed_by_replacement(entry: Entry, kb: dict[str, Entry]) -> date | None:
    """The end date the bookkeeper gave this entry because a later-dated entry replaces it."""
    ends = [new.effective_from - timedelta(days=1) for new in kb.values()
            if _replaces(new, entry.id) and new.effective_from > entry.effective_from]
    return min(ends) if ends else None


def _content(e: Entry, chain_ids: set[str], prose: bool) -> dict:
    """What an entry says, without the fields the system sets (id, status, version, approval, source)."""
    out = {"type": e.type, "entity": e.entity, "effective_from": e.effective_from, "effective_to": e.effective_to,
           "owner": e.owner, "review_by": e.review_by, "languages": sorted(e.languages),
           "relations": sorted((r.kind.value, r.target) for r in e.relations
                               if not (r.kind == RelationKind.supersedes and r.target in chain_ids))}
    out |= {f"fact {f.key}": (type(f.value) is bool, f.value, f.unit, f.provenance) for f in e.facts}
    if prose:
        out |= {"title": e.title.strip(), "body": e.body.strip()}
    return out


def _differences(draft: Entry, head: Entry, chain_ids: set[str], kb: dict[str, Entry], prose: bool) -> list[str]:
    """Names of the fields where the draft differs from the current entry (empty = unchanged)."""
    a, b = _content(head, chain_ids, prose), _content(draft, chain_ids, prose)
    if draft.effective_to is None and head.effective_to is not None \
            and head.effective_to == _closed_by_replacement(head, kb):
        b["effective_to"] = a["effective_to"]  # the end date came from the bookkeeper, not the document
    return [k.removeprefix("fact ") for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]


def _correct(drafts: list[Entry], kb: dict[str, Entry], prose: bool, flagged: dict[str, list[str]],
             warnings: list[str]) -> tuple[list[Entry], list[str], dict[str, str]]:
    """Correction flow for drafts whose id is already in the knowledge base.

    Identical to the current entry (or to an earlier version of it): dropped as unchanged. Different: kept under the id
    `<id>-rN` with version N = current version + 1 and a `supersedes` link to the current
    entry, so the bookkeeper retires the old one (or end-dates it, if the new one starts later).
    """
    kept, unchanged, revisions = [], [], {}
    taken = set(kb) | {d.id for d in drafts}
    for d in drafts:
        if d.id not in kb:
            kept.append(d)
            continue
        chain = _chain(d.id, kb)
        head, ids = chain[-1], {e.id for e in chain}
        same = next((e for e in reversed(chain) if not _differences(d, e, ids, kb, prose)), None)
        if same is not None:  # also an old version uploaded again: it must not undo the correction
            unchanged.append(d.id)
            flagged.pop(d.id, None)
            warnings.append(f"{d.id}: the same as " + (
                "the entry already in the knowledge base" if same is head and head.id == d.id else
                f"the current entry {head.id}" if same is head else
                f"the earlier version {same.id}, which {head.id} has since corrected") + "; left out as unchanged.")
            continue
        diff = _differences(d, head, ids, kb, prose)
        version = head.version + 1
        while (new_id := f"{chain[0].id}-r{version}") in taken:
            version += 1
        taken.add(new_id)
        update = {"id": new_id, "version": version,
                  "relations": [r for r in d.relations if r.target not in ids]
                  + [Relation(kind=RelationKind.supersedes, target=head.id)]}
        if d.effective_to is None and d.effective_from == head.effective_from and head.effective_to is not None \
                and head.effective_to == _closed_by_replacement(head, kb):
            update["effective_to"] = head.effective_to  # a later entry already took over from that date
        kept.append(d.model_copy(update=update))
        revisions[new_id] = head.id
        if d.id in flagged:
            flagged[new_id] = flagged.pop(d.id)
        warnings.append(f"{d.id} is already in the knowledge base and this upload changes it "
                        f"({', '.join(diff)}). Saved as {new_id} (version {version}), which replaces {head.id}.")
    return kept, unchanged, revisions


def run_intake(document: bytes, filename: str, kb_dir: str | Path, llm: LLM | None) -> Intake:
    """Files are keyed relative to the okf-poc root: kb/<type>/<id>.md and inbox/submitted/<doc>."""
    kb, base = _load_kb(Path(kb_dir))
    existing = [e for _, e in kb.values()]
    doc_name = f"{SUBMITTED}/{safe_name(filename)}"
    res = structure(document, doc_name, llm, existing)
    warnings, flagged = list(res.warnings), dict(res.flagged)
    # wording differs between two Gemini runs on one document, so only ready-made entries compare prose
    drafts, unchanged, revisions = _correct(res.entries, {e.id: e for e in existing}, res.mode == "entries",
                                            flagged, warnings)
    # Preview only: these changes are written by the approval step, not by this PR.
    after = apply_supersession(existing + drafts, sources={d.id for d in drafts})
    updates = [(kb[e.id][1], e) for e in after if e.id in kb and e != kb[e.id][1]]
    issues = corpus_issues(after)
    problems = [i.message for i in issues if not i.warning]
    draft_ids = {d.id for d in drafts}
    warnings += [i.message for i in issues if i.warning and i.entry in draft_ids]
    conflicts = find_conflicts(after, only=draft_ids)
    it = Intake(doc_name, drafts, updates, conflicts, problems, warnings, flagged, res.mode,
                unchanged=unchanged, revisions=revisions, base=base)
    it.touches = sorted(f"kb/{kb[new.id][0]}" for _, new in updates)
    if it.empty:
        warnings.append("Nothing to change: no new or changed entries in this upload, so there is no "
                        "pull request to open.")
        return it
    it.files = {doc_name: document}
    it.files |= {f"kb/{d.type.value}/{d.id}.md": dump_entry(d).encode() for d in drafts}
    return it


def _fmt(v) -> str:
    return f"`{v}`"


def pr_body(it: Intake, requester: str | None = None) -> str:
    how = "ready-made OKF entries (Gemini not used)" if it.mode == "entries" else "document read by Gemini"
    lines = [f"Source: `{it.doc}`, {how}" + (f", submitted by {requester}" if requester else ""), "",
             "## New draft entries"]
    for d in it.drafts:
        fixes = f" Corrects `{it.revisions[d.id]}` (version {d.version})." if d.id in it.revisions else ""
        facts = ", ".join(f"{f.key}={_fmt(f.value)}{' ' + f.unit if f.unit else ''}" for f in d.facts)
        lines.append(f"- **{d.id}** ({d.type.value}, {d.entity}, from {d.effective_from}): {facts}{fixes}")
    if not it.drafts:
        lines.append("None.")
    if it.unchanged:
        lines += ["", "## Unchanged (left out)"] + [f"- `{i}`: same as the knowledge base" for i in it.unchanged]
    if it.updates:
        lines += ["", "## Changes to existing entries, applied when a maintainer approves"]
        for old, new in it.updates:
            diffs = [f"{k}: {_fmt(getattr(old, k))} -> {_fmt(getattr(new, k))}"
                     for k in ("status", "effective_to") if getattr(old, k) != getattr(new, k)]
            lines.append(f"- **{new.id}**: {'; '.join(diffs)}")
    lines += ["", "## Conflict report"]
    lines += [f"- **{c.key}**: `{c.entries[0]}` = {_fmt(c.values[0])} vs `{c.entries[1]}` = {_fmt(c.values[1])}. "
              "Same subject, overlapping dates, no supersedes link. A human must decide."
              for c in it.conflicts] or ["No conflicts."]
    if it.problems:
        lines += ["", "## Validation problems (must be fixed before merge)"] + [f"- {p}" for p in it.problems]
    if it.warnings:
        lines += ["", "## Reviewer checks"] + [f"- {w}" for w in it.warnings]
    lines += ["", "## For the maintainer",
              "- [ ] Every value above matches the source document (open it under Files changed).",
              "- [ ] Any conflict is resolved: fix or close this PR, or add a `supersedes` link.",
              "- [ ] Comment `/approve` (a code owner who did not open this PR). The bot marks the drafts approved, "
              "applies the changes listed above and labels the PR `kb-approved`; a refusal comes back as a comment.",
              "- [ ] Merge. The voice agent uses the entries after the next reindex.",
              "", "Generated by okf-poc intake (Gemini structurer)."]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("doc")
    ap.add_argument("--kb", default="kb")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=None, help="dry-run output dir (default: a temp dir)")
    ap.add_argument("--local", action="store_true",
                    help="write the PR's files into this checkout (drafts into --kb) instead of opening a PR; "
                         "approve them with python -m okf_tools.approve")
    a = ap.parse_args()
    from okf_tools import llm
    try:
        it = run_intake(Path(a.doc).read_bytes(), a.doc, a.kb, llm.gemini() if llm.configured() else None)
    except StructurerError as e:
        sys.exit(f"Not accepted: {e}")
    body = pr_body(it)
    if it.empty and not it.problems:
        print(body)
        print("nothing to change: not opening a PR", file=sys.stderr)
        sys.exit(0)
    if a.dry_run:
        out = Path(a.out or tempfile.mkdtemp(prefix="okf-intake-"))
        for rel, text in it.files.items():
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            (out / rel).write_bytes(text)
        print(body)
        print(f"\nfiles written to {out}", file=sys.stderr)
        sys.exit(1 if it.blocked else 0)
    if it.blocked:
        print(body)
        sys.exit("validation problems: not opening a PR")
    if a.local:
        kb = Path(a.kb)
        for rel, content in it.files.items():
            p = kb / rel[3:] if rel.startswith("kb/") else kb.resolve().parent / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
        print(body)
        print(f"\nwrote {len(it.files)} files; approve with: python -m okf_tools.approve {a.kb} --ids "
              + ",".join(d.id for d in it.drafts) + " --by <login>", file=sys.stderr)
        return
    from okf_tools.github_pr import open_pr
    print(open_pr(it, body))


if __name__ == "__main__":
    main()
