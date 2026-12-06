from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/ for fake_firestore
from fake_firestore import FakeFirestore
from voice_agent.config import Settings
from voice_agent.kb.gap_issues import (
    LABEL,
    FirestoreGapRecords,
    GapReporter,
    GitHubIssues,
    LocalGapRecords,
    Nearest,
    build_gap_reporter,
    gap_key,
    load_terms,
    mask,
    names_a_product,
)

ROOT = Path(__file__).resolve().parents[2]
TERMS = load_terms(ROOT / "knowledge")


class FakeTracker:
    def __init__(self, fail: int = 0) -> None:
        self.issues: list[tuple[str, str, list[str]]] = []
        self.comments: list[tuple[int, str]] = []
        self.fail = fail

    def open_issue(self, title: str, body: str, labels: list[str]) -> tuple[int, str]:
        if self.fail:
            self.fail -= 1
            raise RuntimeError("GitHub is down")
        self.issues.append((title, body, labels))
        number = len(self.issues)
        return number, f"https://github.com/o/r/issues/{number}"

    def comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))


class Clock:
    def __init__(self) -> None:
        self.day = date(2026, 12, 6)

    def __call__(self) -> date:
        return self.day


def reporter(tmp_path: Path, tracker: FakeTracker | None, clock: Clock, per_day: int = 20):
    records = LocalGapRecords(tmp_path / "gap_issues.json")
    return GapReporter(records, tracker, terms=TERMS, per_day=per_day, min_score=0.62, today=clock)


# ---------------------------------------------------------------- text rules


@pytest.mark.parametrize(
    ("question", "masked"),
    [
        ("Call me on +91 98450 12345 about E47", "Call me on [number] about E47"),
        ("Send it to ravi.k@example.com please", "Send it to [email] please"),
        ("Unit CP3-004512 shows H29", "Unit [serial] shows H29"),
        ("Patient Ramesh Kumar has a Pulse-12", "Patient [name] has a Pulse-12"),
        ("Dr. Sharma asked about the warranty", "Dr [name] asked about the warranty"),
        (
            "A patient with chest pain, Pulse-3 shows E21",
            "A patient with chest pain, Pulse-3 shows E21",
        ),
        ("Pulse-3 price in 2027?", "Pulse-3 price in 2027?"),
    ],
)
def test_mask_hides_personal_details_and_keeps_product_words(question: str, masked: str) -> None:
    assert mask(question) == masked


def test_same_question_in_other_words_case_or_punctuation_is_one_gap() -> None:
    assert gap_key("What is the Pulse-24 price?") == gap_key("  what is the pulse 24 PRICE ")
    assert gap_key("What is the Pulse-24 price?") != gap_key("What is the Pulse-12 price?")


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is the price of the Cardiora Pulse-24?", True),
        ("What does H77 on the hub mean?", True),
        ("hub ka e99 error kya hai", True),
        ("What dose of aspirin should I give for chest pain?", False),
        ("Tell me a joke", False),
    ],
)
def test_only_questions_about_a_product_or_code_qualify(question: str, expected: bool) -> None:
    assert TERMS, "knowledge/vocabulary.txt should list the product names"
    assert names_a_product(question, TERMS) is expected


# ---------------------------------------------------------------- reporter


def test_first_miss_opens_one_masked_issue(tmp_path: Path) -> None:
    tracker, clock = FakeTracker(), Clock()
    reporter(tmp_path, tracker, clock).report(
        "Price of Cardiora Pulse-24 for patient Anil, call 9845012345?",
        language="en",
        nearest=[Nearest("price-cardiora-pulse-12-2026-q4", 0.55)],
    )

    [(title, body, labels)] = tracker.issues
    assert title.startswith("Content missing: Price of Cardiora Pulse-24 for patient [name]")
    assert labels == [LABEL]
    assert "Anil" not in title + body and "9845012345" not in title + body
    assert "`price-cardiora-pulse-12-2026-q4`: 0.55" in body and "0.62" in body
    assert "Closes #" in body


def test_issue_text_matches_the_scores_it_lists(tmp_path: Path) -> None:
    tracker, clock = FakeTracker(), Clock()
    gaps = reporter(tmp_path, tracker, clock)
    gaps.report(
        "Can the Cardiora Hub pair with Zigbee?",
        language="en",
        nearest=[Nearest("spec-cardiora-hub", 0.69), Nearest("ts-cardiora-hub-h29", 0.64)],
    )
    gaps.report(
        "Cardiora Pulse-24 price?",
        language="en",
        nearest=[Nearest("price-cardiora-pulse-12-2026-q4", 0.55)],
    )

    found, missing = (body for _, body, _ in tracker.issues)
    assert "none reached" not in found and "passed the 0.62 match bar" in found
    assert "lacks this answer" in found
    assert "none reached the 0.62" in missing and "different words" in missing


def test_repeats_count_and_comment_at_most_once_a_day(tmp_path: Path) -> None:
    tracker, clock = FakeTracker(), Clock()
    gaps = reporter(tmp_path, tracker, clock)
    question = "What is the Cardiora Pulse-24 price?"

    gaps.report(question, language="en")
    gaps.report(question.upper(), language="en")  # same day: counted, no comment
    assert len(tracker.issues) == 1 and tracker.comments == []

    clock.day = date(2026, 12, 7)
    gaps.report(question, language="hi")
    gaps.report(question, language="hi")
    assert tracker.comments == [(1, "Asked again: 3 times in all, most recently on 2026-12-07.")]
    record = LocalGapRecords(tmp_path / "gap_issues.json").get(gap_key(question))
    assert record["count"] == 4 and record["issue_url"].endswith("/issues/1")


def test_out_of_scope_questions_are_kept_but_open_no_issue(tmp_path: Path) -> None:
    tracker = FakeTracker()
    reporter(tmp_path, tracker, Clock()).report("Tell me a joke", language="en")
    assert tracker.issues == []
    assert LocalGapRecords(tmp_path / "gap_issues.json").get(gap_key("Tell me a joke"))[
        "state"
    ] == ("no_product")


def test_daily_cap_stops_new_issues_until_the_next_day(tmp_path: Path) -> None:
    tracker, clock = FakeTracker(), Clock()
    gaps = reporter(tmp_path, tracker, clock, per_day=2)
    for code in ("E91", "E92", "E93"):
        gaps.report(f"What does {code} mean on the Pulse-3?", language="en")
    assert len(tracker.issues) == 2

    clock.day = date(2026, 12, 7)  # the capped question gets its issue when asked again
    gaps.report("What does E93 mean on the Pulse-3?", language="en")
    assert len(tracker.issues) == 3 and "E93" in tracker.issues[2][0]


def test_github_failure_is_swallowed_and_retried_next_time(tmp_path: Path) -> None:
    tracker, clock = FakeTracker(fail=1), Clock()
    gaps = reporter(tmp_path, tracker, clock)
    gaps.report("What does E91 mean on the Pulse-3?", language="en")  # must not raise
    assert tracker.issues == []
    gaps.report("What does E91 mean on the Pulse-3?", language="en")
    assert len(tracker.issues) == 1


def test_without_github_gaps_are_recorded_only(tmp_path: Path) -> None:
    reporter(tmp_path, None, Clock()).report("What does E91 mean on the Pulse-3?", language="en")
    record = LocalGapRecords(tmp_path / "gap_issues.json").get(
        gap_key("What does E91 mean on the Pulse-3?")
    )
    assert record["state"] == "no_tracker" and record["count"] == 1


def test_firestore_records_let_only_one_instance_open_the_issue() -> None:
    db = FakeFirestore()
    first, second = FirestoreGapRecords(db), FirestoreGapRecords(db)
    assert first.claim("k", {"count": 1}) is True
    assert second.claim("k", {"count": 1}) is False
    assert first.take_daily_slot("2026-12-06", 1) is True
    assert second.take_daily_slot("2026-12-06", 1) is False


def test_github_client_sends_title_body_and_label() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(
            201, json={"number": 7, "html_url": "https://github.com/o/r/issues/7"}
        )

    client = httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))
    assert GitHubIssues("t", "o/r", client).open_issue("T", "B", [LABEL]) == (
        7,
        "https://github.com/o/r/issues/7",
    )
    assert sent[0].url.path == "/repos/o/r/issues"
    assert b'"labels":["content-missing"]' in sent[0].content.replace(b" ", b"")


def test_build_uses_github_only_when_configured(tmp_path: Path) -> None:
    base = {"_env_file": None, "data_dir": tmp_path, "knowledge_dir": ROOT / "knowledge"}
    assert build_gap_reporter(Settings(**base, gap_issues=False)) is None
    assert build_gap_reporter(Settings(**base))._tracker is None
    built = build_gap_reporter(Settings(**base, github_token="t", github_repo="o/r"))
    assert isinstance(built._tracker, GitHubIssues)
