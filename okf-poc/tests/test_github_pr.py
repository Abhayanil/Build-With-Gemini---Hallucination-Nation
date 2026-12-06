"""Stale-base check (issue #26): a PR built from an old copy of kb/ must not put old content back.

GitHub is faked (fakes.FakeGitHub); nothing here touches the network.
"""
import subprocess
from pathlib import Path

import pytest

from build_reference_kb import reference_entries
from fakes import FakeGitHub, FakeLLM, gold_for
from okf import dump_entry
from okf_tools import github_pr
from okf_tools.intake import blob_sha, run_intake

INBOX = Path(__file__).resolve().parents[1] / "inbox" / "dev"
V1 = "kb/warranty/warranty-vireo-ecg-3-v1.md"
V2 = "kb/warranty/warranty-vireo-ecg-3-v2.md"
E21 = "kb/troubleshooting/ts-vireo-ecg-3-e21.md"


@pytest.fixture
def local(tmp_path):
    """Local kb: the open-ended v1 warranty and one unrelated entry. Returns (kb dir, repo files)."""
    es = {e.id: e for e in reference_entries()}
    files = {V1: dump_entry(es["warranty-vireo-ecg-3-v1"].model_copy(update={"effective_to": None})).encode(),
             E21: dump_entry(es["ts-vireo-ecg-3-e21"]).encode()}
    for rel, content in files.items():
        p = tmp_path / rel[3:]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    return tmp_path, {f"okf-poc/{rel}": c for rel, c in files.items()}


@pytest.fixture
def gh(monkeypatch):
    def install(files, **kw):
        fake = FakeGitHub(files, **kw)
        monkeypatch.setattr(github_pr, "_call", fake)
        return fake
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.delenv("GITHUB_BASE", raising=False)
    monkeypatch.delenv("OKF_REPO_PATH", raising=False)
    return install


def v2_intake(kb):
    name = "d07-warranty-policy-v2.md"
    return run_intake((INBOX / name).read_bytes(), name, kb, FakeLLM(gold_for(name)))


def test_blob_sha_is_the_git_blob_id(tmp_path):
    f = tmp_path / "x.md"
    f.write_bytes(b"---\nid: x\n---\n\nbody\n")
    git = subprocess.run(["git", "hash-object", str(f)], capture_output=True, text=True)
    if git.returncode != 0:
        pytest.skip("git not available")
    assert blob_sha(f.read_bytes()) == git.stdout.strip()
    assert blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def test_intake_records_the_base_it_ran_against(local):
    kb, repo = local
    it = v2_intake(kb)
    assert it.base == {V1: blob_sha(repo[f"okf-poc/{V1}"]), E21: blob_sha(repo[f"okf-poc/{E21}"])}
    assert V2 in it.files and V1 not in it.files  # v2 is new; v1 gets its end date only on approval
    assert it.touches == [V1]


def test_fresh_base_opens_the_pr(local, gh):
    kb, repo = local
    fake = gh(repo)
    assert github_pr.open_pr(v2_intake(kb), "body") == "https://github.com/o/r/pull/7"
    assert fake.bodies["pulls"]["body"] == "body"
    assert {"path": f"okf-poc/{V2}", "mode": "100644", "type": "blob", "sha": "new"} in fake.bodies["trees"]["tree"]


def test_changed_file_on_base_is_refused_before_any_write(local, gh):
    kb, repo = local
    it = v2_intake(kb)
    newer = repo[f"okf-poc/{V1}"].replace(b"value: 24", b"value: 30")  # someone corrected v1 on main meanwhile
    assert newer != repo[f"okf-poc/{V1}"]
    fake = gh({**repo, f"okf-poc/{V1}": newer})
    with pytest.raises(github_pr.StaleBase) as e:
        github_pr.open_pr(it, "body")
    assert f"{V1} (changed on the base branch)" in str(e.value) and "check the document again" in str(e.value)
    assert fake.writes == []  # no blob, tree, commit, branch or PR


def test_new_file_that_already_exists_on_base_is_refused(local, gh):
    kb, repo = local
    it = v2_intake(kb)
    fake = gh({**repo, f"okf-poc/{V2}": b"someone else's v2"})
    with pytest.raises(github_pr.StaleBase, match="warranty-vireo-ecg-3-v2.md \\(added to the base branch\\)"):
        github_pr.open_pr(it, "body")
    assert fake.writes == []


def test_file_removed_on_base_is_refused(local, gh):
    kb, repo = local
    it = v2_intake(kb)
    fake = gh({k: v for k, v in repo.items() if not k.endswith(V1)})
    with pytest.raises(github_pr.StaleBase, match="removed from the base branch"):
        github_pr.open_pr(it, "body")
    assert fake.writes == []


def test_drift_in_files_the_pr_does_not_touch_is_noted_not_refused(local, gh):
    kb, repo = local
    it = v2_intake(kb)
    fake = gh({**repo, f"okf-poc/{E21}": b"edited on main", "okf-poc/kb/product_spec/spec-new.md": b"new on main",
               "README.md": b"not kb"})
    assert github_pr.open_pr(it, "body").endswith("/pull/7")
    body = fake.bodies["pulls"]["body"]
    assert body.startswith("body") and "2 other knowledge-base file(s) on `main` differ" in body
    assert f"`{E21}`" in body and "`kb/product_spec/spec-new.md`" in body and "README" not in body


def test_truncated_tree_falls_back_to_one_lookup_per_written_file(local, gh):
    kb, repo = local
    it = v2_intake(kb)
    fake = gh(repo, truncated=True)
    assert github_pr.open_pr(it, "body").endswith("/pull/7")
    looked_up = sorted(p.split("/contents/")[1].split("?")[0] for m, p in fake.calls if "/contents/" in p)
    assert looked_up == [f"okf-poc/{V1}", f"okf-poc/{V2}"]
    assert all(p.endswith("?ref=head0") for m, p in fake.calls if "/contents/" in p)

    newer = repo[f"okf-poc/{V1}"] + b"\nedited on main\n"
    fake = gh({**repo, f"okf-poc/{V1}": newer}, truncated=True)
    with pytest.raises(github_pr.StaleBase):
        github_pr.open_pr(it, "body")
    assert fake.writes == []


def test_repo_root_layout(local, gh, monkeypatch):
    kb, repo = local
    monkeypatch.setenv("OKF_REPO_PATH", "")
    fake = gh({k.removeprefix("okf-poc/"): v for k, v in repo.items()})
    assert github_pr.open_pr(v2_intake(kb), "body").endswith("/pull/7")
    assert "differ" not in fake.bodies["pulls"]["body"]


def test_pr_carries_the_derived_knowledge_files(local, gh, monkeypatch):
    """With DERIVE set, the PR also writes and deletes what the sync says, under knowledge/ only."""
    kb, repo = local
    stale = "knowledge/entries/old/gone.md"
    fake = gh({**repo, stale: b"generated\n"})
    seen = {}

    def derive(root):
        seen["kb"] = sorted(p.relative_to(root).as_posix() for p in (root / "okf-poc" / "kb").rglob("*.md"))
        seen["stale"] = (root / stale).read_bytes()
        return {"knowledge/compiled/facts.json": b"{}\n"}, [stale], []

    monkeypatch.setattr(github_pr, "DERIVE", derive)
    github_pr.open_pr(v2_intake(kb), "body")

    assert f"okf-poc/{V2}" in seen["kb"] and f"okf-poc/{V1}" in seen["kb"]  # base kb + this intake
    assert seen["stale"] == b"generated\n"
    tree = {t["path"]: t["sha"] for t in fake.bodies["trees"]["tree"]}
    assert "knowledge/compiled/facts.json" in tree and tree[stale] is None
    assert "Agent knowledge" in fake.bodies["pulls"]["body"]


def test_derive_problems_or_stray_paths_leave_knowledge_alone(local, gh, monkeypatch):
    kb, repo = local
    for result, expect in [
        (({}, [], ["spec-x: a hand-written entry already uses this id"]), "hand-written entry"),
        (({"okf-poc/kb/x.md": b"x"}, [], []), "outside knowledge/"),
    ]:
        fake = gh(repo)
        monkeypatch.setattr(github_pr, "DERIVE", lambda root, r=result: r)
        github_pr.open_pr(v2_intake(kb), "body")
        assert not [t for t in fake.bodies["trees"]["tree"] if t["path"].startswith(("knowledge/", "okf-poc/kb/x"))]
        assert expect in fake.bodies["pulls"]["body"]
