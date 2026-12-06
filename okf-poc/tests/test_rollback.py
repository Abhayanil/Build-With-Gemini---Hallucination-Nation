"""scripts/rollback.sh in a scratch git repository: after the 2027 Q1 price change is rolled
back, a question about January 2027 gets the earlier price again."""
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from build_reference_kb import reference_entries
from okf import dump_entry
from okf_tools.search import search

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "rollback.sh"
pytestmark = pytest.mark.skipif(not (shutil.which("git") and shutil.which("bash")), reason="needs git and bash")
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull,
       "GIT_CONFIG_NOSYSTEM": "1"}
JAN = date(2027, 1, 15)


def run(repo, *cmd, ok=True):
    # The ceiling stops git from ever acting on a repository above the scratch one.
    env = {**ENV, "GIT_CEILING_DIRECTORIES": str(Path(repo).parent)}
    r = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True)
    assert not ok or r.returncode == 0, r.stdout + r.stderr
    return r


def write(repo, entries):
    for e in entries:
        p = repo / "kb" / e.type.value / f"{e.id}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(dump_entry(e), encoding="utf-8")


def price(repo):
    hits = search("What is the price of the Vireo ECG-3?", "en", JAN, repo / "kb")
    return hits[0]["facts"]["list_price_inr"] if hits else None


@pytest.fixture
def repo(tmp_path):
    """main has the 2026 Q4 prices; pull request 7 (a merge commit) brings in 2027 Q1."""
    ref = reference_entries()
    q1 = [e for e in ref if e.id.endswith("-2027-q1")]
    before = [e.model_copy(update={"effective_to": None}) if e.id.endswith("-2026-q4") else e
              for e in ref if e not in q1]
    run(tmp_path, "git", "init", "-q", "-b", "main")
    write(tmp_path, before)
    run(tmp_path, "git", "add", "-A")
    run(tmp_path, "git", "commit", "-q", "-m", "Q4 prices")
    run(tmp_path, "git", "switch", "-q", "-c", "kb/q1")
    write(tmp_path, ref)  # adds the Q1 entries and end-dates the Q4 ones
    run(tmp_path, "git", "add", "-A")
    run(tmp_path, "git", "commit", "-q", "-m", "KB intake: price list 2027 Q1")
    run(tmp_path, "git", "switch", "-q", "main")
    run(tmp_path, "git", "merge", "-q", "--no-ff", "-m", "Merge pull request #7", "kb/q1")
    return tmp_path


def head(repo):
    return run(repo, "git", "rev-parse", "HEAD").stdout.strip()


def test_dry_run_shows_the_plan_and_changes_nothing(repo):
    merge = head(repo)
    out = run(repo, "bash", str(SCRIPT), "7", "--commit", merge).stdout
    assert "Merge pull request #7" in out and "price-vireo-ecg-3-2027-q1.md" in out
    assert "git revert --no-edit -m 1" in out and "Nothing was changed." in out
    assert head(repo) == merge and price(repo) == 41500
    assert run(repo, "git", "branch", "--list", "rollback/*").stdout == ""


def test_execute_reverts_on_a_branch_and_the_earlier_price_is_served_again(repo):
    merge = head(repo)
    assert price(repo) == 41500
    out = run(repo, "bash", str(SCRIPT), "7", "--execute", "--commit", merge).stdout
    assert "Rolled back #7 on branch rollback/pr-7" in out
    assert run(repo, "git", "branch", "--show-current").stdout.strip() == "rollback/pr-7"
    assert price(repo) == 38000  # the Q4 price is open-ended again
    assert not (repo / "kb" / "pricing_scheme" / "price-vireo-ecg-3-2027-q1.md").exists()
    assert run(repo, "git", "rev-parse", "main").stdout.strip() == merge  # main is untouched


def test_a_squash_merged_pull_request_is_reverted_too(repo):
    run(repo, "git", "reset", "-q", "--hard", "HEAD^")  # back to Q4 only
    run(repo, "git", "merge", "-q", "--squash", "kb/q1")
    run(repo, "git", "commit", "-q", "-m", "KB intake: price list 2027 Q1 (#7)")
    run(repo, "bash", str(SCRIPT), "7", "--execute", "--commit", head(repo))
    assert price(repo) == 38000


def test_it_refuses_a_dirty_tree_an_unknown_commit_and_bad_arguments(repo):
    merge = head(repo)
    (repo / "kb" / "note.txt").write_text("uncommitted")
    r = run(repo, "bash", str(SCRIPT), "7", "--execute", "--commit", merge, ok=False)
    assert r.returncode == 1 and "uncommitted changes" in r.stderr and head(repo) == merge
    r = run(repo, "bash", str(SCRIPT), "7", "--commit", "0" * 40, ok=False)
    assert r.returncode == 1 and "Commit not found" in r.stderr
    assert run(repo, "bash", str(SCRIPT), ok=False).returncode == 2
    assert run(repo, "bash", str(SCRIPT), "seven", ok=False).returncode == 2
