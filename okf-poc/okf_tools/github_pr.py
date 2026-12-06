"""Open a PR with the intake files through the GitHub REST API (no git checkout needed).

Env: GITHUB_TOKEN (contents + pull requests write), GITHUB_REPO (owner/name),
GITHUB_BASE (default main), OKF_REPO_PATH (where okf-poc sits in the repo, default okf-poc).
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.request

API = "https://api.github.com"


def configured() -> bool:
    return bool(os.getenv("GITHUB_TOKEN") and os.getenv("GITHUB_REPO"))


def _call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API}{path}", method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def open_pr(intake, body: str) -> str:
    """Create branch + one commit + PR. Returns the PR URL."""
    repo, base = os.environ["GITHUB_REPO"], os.getenv("GITHUB_BASE", "main")
    root = os.getenv("OKF_REPO_PATH", "okf-poc").strip("/")
    head_sha = _call("GET", f"/repos/{repo}/git/ref/heads/{base}")["object"]["sha"]
    base_tree = _call("GET", f"/repos/{repo}/git/commits/{head_sha}")["tree"]["sha"]
    tree = []
    for rel, content in intake.files.items():
        blob = _call("POST", f"/repos/{repo}/git/blobs",
                     {"content": base64.b64encode(content).decode(), "encoding": "base64"})
        tree.append({"path": f"{root}/{rel}" if root else rel, "mode": "100644", "type": "blob",
                     "sha": blob["sha"]})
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
