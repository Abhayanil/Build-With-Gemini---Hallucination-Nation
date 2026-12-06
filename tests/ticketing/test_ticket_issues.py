"""Support tickets mirrored as GitHub issues (voice_agent/ticketing/ticket_issues.py)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx

from voice_agent.config import Settings
from voice_agent.contracts import Priority, TicketCreate
from voice_agent.kb.gap_issues import LocalGapRecords
from voice_agent.ticketing.store import SqliteTicketStore
from voice_agent.ticketing.ticket_issues import (
    LABEL,
    GitHubTicketIssues,
    MirroredTicketStore,
    TicketIssues,
    with_ticket_issues,
)


class FakeTracker:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.issues: list[tuple[str, str, list[str]]] = []
        self.comments: list[tuple[int, str]] = []
        self.closed: list[int] = []

    def open_issue(self, title: str, body: str, labels: list[str]) -> tuple[int, str]:
        if self.fail:
            raise httpx.ConnectError("GitHub is down")
        self.issues.append((title, body, labels))
        number = len(self.issues)
        return number, f"https://github.com/o/r/issues/{number}"

    def comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))

    def close(self, number: int) -> None:
        self.closed.append(number)


def mirrored(tmp_path: Path, tracker: FakeTracker, per_day: int = 20) -> MirroredTicketStore:
    issues = TicketIssues(
        LocalGapRecords(tmp_path / "ticket_issues.json"),
        tracker,
        per_day=per_day,
        today=lambda: date(2026, 12, 6),
        run=lambda job: job(),  # synchronous in tests
    )
    return MirroredTicketStore(SqliteTicketStore(tmp_path / "t.db"), issues)


TICKET = TicketCreate(
    summary="Cardiora Pulse-3 shows E47 for patient Anil, call 9845012345",
    description="Customer Ravi Kumar at Shanti Clinic, serial CP3-004512, ravi@clinic.in",
    customer="Ravi Kumar",
    priority=Priority.HIGH,
    asset_serial="CP3-004512",
    fault_id="E47",
)


def test_a_new_ticket_opens_one_labelled_masked_issue(tmp_path: Path) -> None:
    tracker = FakeTracker()
    ticket = mirrored(tmp_path, tracker).create_ticket(TICKET)

    [(title, body, labels)] = tracker.issues
    assert title.startswith(f"Support ticket created: {ticket.id} · Cardiora Pulse-3 shows E47")
    assert labels == [LABEL, "priority: high"]
    public = title + body
    for secret in ("Ravi", "Kumar", "Anil", "9845012345", "CP3-004512", "ravi@clinic.in"):
        assert secret not in public, secret
    assert f"`{ticket.id}`" in body and "Priority: high" in body and "`E47`" in body


def test_a_long_title_never_shows_part_of_a_number(tmp_path: Path) -> None:
    tracker = FakeTracker()
    summary = "TEST ticket: Cardiora Pulse-3 shows E47 for patient Anil, call 9845012345"
    mirrored(tmp_path, tracker).create_ticket(TicketCreate(summary=summary))
    [(title, _, _)] = tracker.issues
    assert "984501" not in title and "Anil" not in title


def test_notes_become_comments_and_cancel_closes(tmp_path: Path) -> None:
    tracker = FakeTracker()
    store = mirrored(tmp_path, tracker)
    ticket = store.create_ticket(TICKET)

    store.update_ticket(ticket.id, note="Visit booked; call Dr Mehta on 9845012345")
    store.update_ticket(ticket.id, status="cancelled", note="Cancelled: plan could not finish.")
    store.update_ticket(ticket.id, note="after close")  # the issue is closed: nothing more

    assert [n for n, _ in tracker.comments] == [1, 1, 1]
    assert "Visit booked" in tracker.comments[0][1] and "9845012345" not in tracker.comments[0][1]
    assert "Mehta" not in tracker.comments[0][1]
    assert "cancelled" in tracker.comments[2][1]
    assert tracker.closed == [1]


def test_github_failure_never_breaks_the_ticket(tmp_path: Path) -> None:
    store = mirrored(tmp_path, FakeTracker(fail=True))
    ticket = store.create_ticket(TICKET)
    assert store.get_ticket(ticket.id) is not None
    assert store.update_ticket(ticket.id, note="still works") is not None


def test_daily_limit(tmp_path: Path) -> None:
    tracker = FakeTracker()
    store = mirrored(tmp_path, tracker, per_day=1)
    store.create_ticket(TICKET)
    second = store.create_ticket(TICKET)
    store.update_ticket(second.id, note="no issue to comment on")
    assert len(tracker.issues) == 1 and tracker.comments == []


def test_store_reads_pass_through(tmp_path: Path) -> None:
    store = mirrored(tmp_path, FakeTracker())
    ticket = store.create_ticket(TICKET)
    assert [t.id for t in store.list_tickets()] == [ticket.id]
    assert store.update_ticket("TKT-9999", note="x") is None


def test_only_on_when_github_is_configured(tmp_path: Path) -> None:
    base = {"_env_file": None, "data_dir": tmp_path}
    plain = SqliteTicketStore(tmp_path / "t.db")
    assert with_ticket_issues(plain, Settings(**base)) is plain
    assert (
        with_ticket_issues(
            plain, Settings(**base, github_token="t", github_repo="o/r", ticket_issues=False)
        )
        is plain
    )
    assert isinstance(
        with_ticket_issues(plain, Settings(**base, github_token="t", github_repo="o/r")),
        MirroredTicketStore,
    )


def test_github_client_closes_an_issue() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={})

    client = httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))
    GitHubTicketIssues("t", "o/r", client).close(7)
    assert sent[0].method == "PATCH" and sent[0].url.path == "/repos/o/r/issues/7"
    assert json.loads(sent[0].content) == {"state": "closed"}
