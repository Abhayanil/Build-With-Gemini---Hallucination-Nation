"""Gaps (unanswered questions) and the freshness check (entries past review_by)."""
from datetime import date

import pytest

from build_reference_kb import reference_entries
from okf import Status, dump_entry
from okf_tools import freshness, gaps, github_pr
from okf_tools.storage import MemoryDocs

TODAY = date(2026, 12, 6)


@pytest.fixture
def github(monkeypatch):
    """GitHub configured, with every API call recorded and answered by this fake."""
    calls, open_issues = [], []

    def fake_call(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return list(open_issues)
        issue = {"title": body["title"], "html_url": f"https://github.com/o/r/issues/{len(calls)}"}
        open_issues.append(issue)
        return issue

    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.setattr(github_pr, "_call", fake_call)
    return calls


# ---- gaps

def test_the_same_question_is_one_gap_however_it_is_typed():
    docs = MemoryDocs()
    first = gaps.record(docs, "ECG-24 की कीमत क्या है?", "hi", today=TODAY)
    again = gaps.record(docs, "  ecg-24 की कीमत   क्या है ", "hi", today=date(2026, 12, 9))
    other = gaps.record(docs, "ECG-24 की वारंटी क्या है?", "hi", today=TODAY)

    assert first["id"] == again["id"] != other["id"]
    assert (again["count"], again["first_seen"], again["last_seen"]) == (2, "2026-12-06", "2026-12-09")
    assert again["question"] == "ECG-24 की कीमत क्या है?"  # as first asked
    assert len(docs.all("gaps")) == 2


def test_by_default_no_issue_is_opened_even_with_github_configured(github, monkeypatch):
    monkeypatch.delenv("OKF_GAPS_ISSUES", raising=False)
    assert gaps.record(MemoryDocs(), "What is the price of the ECG-24?", "en")["issue_url"] is None
    assert github == []


def test_with_issues_on_the_first_sighting_opens_one_labelled_gap(github, monkeypatch):
    monkeypatch.setenv("OKF_GAPS_ISSUES", "1")
    docs = MemoryDocs()
    first = gaps.record(docs, "What is the price of the ECG-24?", "en", as_of=TODAY, transcript_id="t-81")
    gaps.record(docs, "what is the price of the ECG-24", "en")

    ((method, path, body),) = github  # one call, not two
    assert (method, path) == ("POST", "/repos/o/r/issues") and body["labels"] == ["gap"]
    assert body["title"] == "KB gap: What is the price of the ECG-24?" and "t-81" in body["body"]
    assert first["issue_url"] and docs.all("gaps")[0]["count"] == 2


def test_a_github_failure_still_records_the_gap(monkeypatch):
    def down(*a):
        raise OSError("no network")

    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.setenv("OKF_GAPS_ISSUES", "1")
    monkeypatch.setattr(github_pr, "_call", down)
    docs = MemoryDocs()
    assert gaps.record(docs, "Any question", "en")["issue_url"] is None and len(docs.all("gaps")) == 1


# ---- freshness

def entries():
    by_id = {e.id: e for e in reference_entries()}

    def with_review(entry_id, review_by, **more):
        return by_id[entry_id].model_copy(update={"review_by": review_by, **more})

    return [
        with_review("spec-vireo-ecg-3", date(2026, 11, 1)),                    # overdue
        with_review("spec-vireo-link", date(2026, 6, 30)),                     # more overdue
        with_review("spec-vireo-ecg-12", TODAY),                               # due today: not yet late
        with_review("warranty-vireo-ecg-3-v2", date(2027, 6, 1)),              # in the future
        by_id["ts-vireo-ecg-3-e21"],                                           # no review date at all
        with_review("warranty-vireo-ecg-3-v1", date(2026, 1, 1)),              # overdue but already ended
        with_review("ts-vireo-ecg-3-e34", date(2026, 1, 1), status=Status.draft, approved_by=None),  # never served
    ]


def test_find_stale_reports_only_served_entries_past_their_review_date():
    assert [e.id for e in freshness.find_stale(entries(), TODAY)] == ["spec-vireo-link", "spec-vireo-ecg-3"]
    assert freshness.find_stale([e for e in entries() if e.review_by is None], date(2099, 1, 1)) == []


def test_one_issue_per_stale_entry_and_none_twice(github):
    stale = freshness.find_stale(entries(), TODAY)
    opened, skipped = freshness.open_issues(stale, TODAY)
    assert len(opened) == 2 and skipped == []
    posts = [body for method, _, body in github if method == "POST"]
    assert [p["title"] for p in posts] == ["Stale KB entry: spec-vireo-link", "Stale KB entry: spec-vireo-ecg-3"]
    assert all(p["labels"] == ["stale"] for p in posts)
    assert "Owner: Product Management (Devices)" in posts[0]["body"] and "159 days overdue" in posts[0]["body"]

    # The next scheduled run finds those issues still open and opens nothing.
    opened, skipped = freshness.open_issues(stale, TODAY)
    assert opened == [] and skipped == ["spec-vireo-link", "spec-vireo-ecg-3"]
    assert sum(method == "POST" for method, _, _ in github) == 2


def test_the_command_lists_stale_entries_and_only_opens_issues_when_asked(tmp_path, capsys, github):
    for e in entries():
        (tmp_path / f"{e.id}.md").write_text(dump_entry(e), encoding="utf-8")

    assert freshness.main([str(tmp_path), "--today", "2026-12-06"]) == 0
    out = capsys.readouterr().out
    assert "STALE spec-vireo-link: review was due 2026-06-30" in out and out.count("STALE") == 2
    assert github == []

    assert freshness.main([str(tmp_path), "--today", "2026-12-06", "--open-issues"]) == 0
    assert "2 issue(s) opened, 0 already open" in capsys.readouterr().out
    assert freshness.main([str(tmp_path), "--today", "2026-01-01"]) == 0
    assert "OK no entry is past its review date" in capsys.readouterr().out
