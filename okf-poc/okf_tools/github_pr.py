"""Open a PR with the intake files through the GitHub REST API (no git checkout needed).

Env: GITHUB_TOKEN (contents + pull requests write), GITHUB_REPO (owner/name),
GITHUB_BASE (default main), OKF_REPO_PATH (where okf-poc sits in the repo, default okf-poc).

Stale-base check: the intake ran against a local copy of kb/, and the commit is built on the
tip of the base branch. Before anything is written, every kb file the PR would write, and
every kb file whose entry changes when the PR is approved, is
compared (git blob sha) with the base branch. If the branch has a different version of a file
the intake changed, or already has a file the intake believes is new, the PR is refused:
committing it would silently put the old content back.

Derived files: the voice agent answers from `knowledge/`, generated from kb/ by its
`scripts/sync_okf.py`. When the app sets `DERIVE`, the PR also carries those generated files,
worked out from the base branch's kb/ and knowledge/ with this intake's files applied, so the
PR's checks pass and a merge can deploy without a hand-run sync. Run on its own (no DERIVE),
the PR changes kb/ only, as before.
"""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://api.github.com"


# (repo root with <okf root>/kb and knowledge/) -> (writes, deletes, problems); paths are
# relative to that root. Set by the app (voice_agent/intake.py); None leaves knowledge/ alone.
Derive = Callable[[Path], tuple[dict[str, bytes], list[str], list[str]]]
DERIVE: Derive | None = None
KNOWLEDGE = "knowledge/"


class StaleBase(Exception):
    """The knowledge base on the base branch changed since the intake's copy was read."""


def configured() -> bool:
    return bool(os.getenv("GITHUB_TOKEN") and os.getenv("GITHUB_REPO"))


def _call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API}{path}", method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def _blob_on_base(repo: str, commit_sha: str, path: str) -> str | None:
    try:
        return _call("GET", f"/repos/{repo}/contents/{path}?ref={commit_sha}").get("sha")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def _base_blobs(repo: str, commit_sha: str, tree_sha: str, paths: list[str]) -> tuple[dict[str, str], bool]:
    """(path -> blob sha on the base branch, whether the whole tree was read).

    One recursive tree call; for a repository too large for that, one call per path we write.
    """
    listing = _call("GET", f"/repos/{repo}/git/trees/{tree_sha}?recursive=1")
    if not listing.get("truncated"):
        return {x["path"]: x["sha"] for x in listing.get("tree", []) if x.get("type") == "blob"}, True
    found = {p: _blob_on_base(repo, commit_sha, p) for p in paths}
    return {p: sha for p, sha in found.items() if sha}, False


def _checked(intake) -> list[str]:
    """kb files the PR writes now, or changes when it is approved."""
    paths = set(intake.files) | set(getattr(intake, "touches", []))
    return sorted(rel for rel in paths if rel.startswith("kb/"))


def check_base(intake, blobs: dict[str, str], root: str, complete: bool = True) -> list[str]:
    """Raise StaleBase if the PR would overwrite newer work on the base branch.

    Returns the other kb files that differ between the base branch and the intake's copy;
    they are not written by this PR, so they do not block, but the checks did not see them.
    """
    at = (lambda rel: f"{root}/{rel}") if root else (lambda rel: rel)
    known = getattr(intake, "base", {})
    stale = []
    checked = _checked(intake)
    for rel in checked:
        mine, theirs = known.get(rel), blobs.get(at(rel))
        if mine != theirs:
            stale.append(f"{rel} ({'changed on' if mine and theirs else 'added to' if theirs else 'removed from'} "
                         f"the base branch)")
    if stale:
        raise StaleBase("The knowledge base has changed since this document was checked: " + "; ".join(stale)
                        + ". Nothing was written. Update the local copy (git pull) and check the document again.")
    if not complete:
        return []
    prefix = at("kb/")
    theirs_kb = {p[len(at("")):]: sha for p, sha in blobs.items() if p.startswith(prefix) and p.endswith(".md")}
    return sorted(rel for rel in known.keys() | theirs_kb.keys()
                  if rel not in checked and known.get(rel) != theirs_kb.get(rel))


def _drift_note(drift: list[str], base: str) -> str:
    shown = ", ".join(f"`{p}`" for p in drift[:10]) + (f" and {len(drift) - 10} more" if len(drift) > 10 else "")
    return (f"\n\n## Base branch differs from the checked copy\n{len(drift)} other knowledge-base file(s) on "
            f"`{base}` differ from the copy these checks ran against: {shown}. This PR does not touch them, but "
            f"the conflict report above did not see them. Rely on the CI validation of this PR, or re-run the "
            f"intake on an up-to-date copy.")


def _read_blob(repo: str, sha: str) -> bytes:
    return base64.b64decode(_call("GET", f"/repos/{repo}/git/blobs/{sha}")["content"])


def derived_changes(repo: str, blobs: dict[str, str], files: dict[str, bytes], root: str,
                    derive: Derive) -> tuple[dict[str, bytes], list[str], list[str]]:
    """The knowledge/ files this PR must also write and delete, and any problems.

    Rebuilds the base branch's kb/ and knowledge/ in a temporary folder, lays this intake's
    files over it, and asks `derive` what the sync would change.
    """
    kb = f"{root}/kb/" if root else "kb/"
    wanted = sorted(p for p in blobs if p.startswith((kb, KNOWLEDGE)))
    with ThreadPoolExecutor(max_workers=8) as pool:  # a few dozen small files
        contents = dict(zip(wanted, pool.map(lambda p: _read_blob(repo, blobs[p]), wanted)))
    with tempfile.TemporaryDirectory(prefix="okf-derive-") as tmp:
        base = Path(tmp)
        for rel, content in {**contents, **files}.items():
            target = base / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        (base / kb).mkdir(parents=True, exist_ok=True)
        (base / KNOWLEDGE).mkdir(parents=True, exist_ok=True)
        writes, deletes, problems = derive(base)
    outside = [p for p in [*writes, *deletes] if not p.startswith(KNOWLEDGE)]
    if outside:  # the sync may only touch knowledge/
        return {}, [], [f"the sync wanted to change files outside knowledge/: {', '.join(outside[:5])}"]
    return writes, deletes, problems


def _derived_note(writes: dict[str, bytes], deletes: list[str], problems: list[str], why: str = "") -> str:
    if why:
        return f"\n\n## Agent knowledge\n`knowledge/` was not updated: {why}. Run `scripts/sync_okf.py` before merging."
    if problems:
        shown = "\n".join(f"- {p}" for p in problems[:10])
        return ("\n\n## Agent knowledge\n`knowledge/` was not updated, because the sync found problems:\n"
                f"{shown}")
    if not writes and not deletes:
        return ""
    return (f"\n\n## Agent knowledge\nThis PR also updates {len(writes)} and removes {len(deletes)} generated "
            "file(s) in `knowledge/`, the copy the voice agent answers from (`scripts/sync_okf.py`). Drafts are "
            "never served; `/approve` re-syncs them, and merging deploys them.")


def open_pr(intake, body: str) -> str:
    """Create branch + one commit + PR. Returns the PR URL. Raises StaleBase before writing anything."""
    repo, base = os.environ["GITHUB_REPO"], os.getenv("GITHUB_BASE", "main")
    root = os.getenv("OKF_REPO_PATH", "okf-poc").strip("/")
    path = (lambda rel: f"{root}/{rel}") if root else (lambda rel: rel)
    head_sha = _call("GET", f"/repos/{repo}/git/ref/heads/{base}")["object"]["sha"]
    base_tree = _call("GET", f"/repos/{repo}/git/commits/{head_sha}")["tree"]["sha"]
    blobs, complete = _base_blobs(repo, head_sha, base_tree,
                                  [path(rel) for rel in _checked(intake)])
    drift = check_base(intake, blobs, root, complete)
    if drift:
        body += _drift_note(drift, base)
    files = {path(rel): content for rel, content in intake.files.items()}
    deletes: list[str] = []
    if DERIVE is not None:
        if not complete:
            body += _derived_note({}, [], [], "the repository is too large to read in one call")
        else:
            try:
                writes, deletes, problems = derived_changes(repo, blobs, files, root, DERIVE)
            except Exception as e:  # the PR is still useful; CI will report knowledge/ out of step
                writes, deletes, problems = {}, [], [f"{type(e).__name__}: {e}"]
            body += _derived_note(writes, deletes, problems)
            if not problems:
                files.update(writes)
            else:
                deletes = []
    tree = []
    for repo_path, content in files.items():
        blob = _call("POST", f"/repos/{repo}/git/blobs",
                     {"content": base64.b64encode(content).decode(), "encoding": "base64"})
        tree.append({"path": repo_path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    tree += [{"path": repo_path, "mode": "100644", "type": "blob", "sha": None} for repo_path in deletes]
    tree_sha = _call("POST", f"/repos/{repo}/git/trees", {"base_tree": base_tree, "tree": tree})["sha"]
    doc = intake.doc.rsplit("/", 1)[-1]
    commit = _call("POST", f"/repos/{repo}/git/commits", {
        "message": f"KB intake: {doc}\n\n{len(intake.drafts)} draft entries, "
                   f"{len(intake.updates)} bookkeeper updates, {len(intake.conflicts)} conflicts.",
        "tree": tree_sha, "parents": [head_sha]})
    branch = f"kb/{re.sub(r'[^a-z0-9]+', '-', doc.lower()).strip('-')[:40]}-{int(time.time())}"
    _call("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
    pr = _call("POST", f"/repos/{repo}/pulls",
               {"title": f"KB intake: {doc}", "head": branch, "base": base, "body": body})
    labels = ["kb-change"] + (["needs-human"] if intake.conflicts else [])
    try:
        _call("POST", f"/repos/{repo}/issues/{pr['number']}/labels", {"labels": labels})
    except Exception:  # labels are a convenience; the PR body already has the conflict report
        pass
    return pr["html_url"]


def _stage(pr: dict) -> str:
    """Where a knowledge PR is, in the uploader's words. kb-approved is set by .github/workflows/okf-approve.yml."""
    labels = {lb["name"] for lb in pr.get("labels", [])}
    if pr.get("merged_at"):
        return "live" if "kb-approved" in labels else "merged_unapproved"
    if pr.get("state") == "closed":
        return "closed"
    if "kb-approved" in labels:
        return "approved"
    return "needs_decision" if "needs-human" in labels else "waiting"


def pr_status(numbers: list[int]) -> list[dict]:
    """The stage of each knowledge PR the uploader opened; a PR that can't be read is reported as unknown."""
    repo, out = os.environ["GITHUB_REPO"], []
    for n in numbers:
        try:
            pr = _call("GET", f"/repos/{repo}/pulls/{n}")
            out.append({"number": n, "url": pr["html_url"], "title": pr["title"], "stage": _stage(pr)})
        except Exception:
            out.append({"number": n, "url": None, "title": None, "stage": "unknown"})
    return out
