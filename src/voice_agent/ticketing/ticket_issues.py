"""Mirror support tickets as GitHub issues, so the support team sees them in the tracker.

When a ticket is created (by the voice agent, a workflow or the REST API), an issue titled
"Support ticket created: TKT-0007 · <summary>" is opened with the labels `support-ticket`
and `priority: <low|medium|high>`. After that:

- each note added to the ticket becomes a comment on its issue;
- cancelling the ticket comments and closes the issue.

The ticket store stays the record. The issue is a view of it: closing an issue by hand does
not change the ticket.

The repository is public, so the issue never shows the customer or the device serial, and
the summary, description and notes are masked the same way as content-missing issues
(phone numbers, emails, serials, names after a title). Masking is best effort; the full
ticket stays only in the ticket store.

Nothing here may slow down or break a ticket: GitHub calls run on one background thread
after the ticket is saved, in the order they happened, and every failure is logged and
swallowed. At most `ticket_issues_per_day` new issues a day (India date).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, Protocol

from voice_agent.clock import LOCAL_TIME, local_today
from voice_agent.config import Settings
from voice_agent.contracts import (
    DeviceFault,
    DeviceFaultCreate,
    Ticket,
    TicketCreate,
    TicketStore,
)
from voice_agent.kb.gap_issues import (
    FirestoreGapRecords,
    GapRecords,
    GitHubIssues,
    LocalGapRecords,
    mask,
)

logger = logging.getLogger(__name__)

LABEL = "support-ticket"
TITLE_PREFIX = "Support ticket created: "
MAX_TEXT = 1500


class TicketTracker(Protocol):
    def open_issue(self, title: str, body: str, labels: list[str]) -> tuple[int, str]: ...

    def comment(self, number: int, body: str) -> None: ...

    def close(self, number: int) -> None: ...


def priority_label(priority: str) -> str:
    return f"priority: {priority}"


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _public(text: str | None, limit: int = MAX_TEXT) -> str:
    # Mask before shortening: a number cut short no longer looks like one and would leak.
    return _clip(mask(" ".join((text or "").split())), limit)


def title_for(ticket: Ticket) -> str:
    return f"{TITLE_PREFIX}{ticket.id} · {_public(ticket.summary, 70)}"


def body_for(ticket: Ticket) -> str:
    created = ticket.created_at.astimezone(LOCAL_TIME).strftime("%Y-%m-%d %H:%M IST")
    lines = [
        "A support ticket was created in Bolo.",
        "",
        f"- Ticket: `{ticket.id}`",
        f"- Priority: {ticket.priority.value}",
        f"- Created: {created}",
    ]
    if ticket.fault_id:
        lines.append(f"- Fault: `{_public(ticket.fault_id, 60)}`")
    if ticket.plan_id:
        lines.append(f"- Workflow plan: `{_public(ticket.plan_id, 60)}`")
    if ticket.chargeable_inr is not None:
        lines.append(f"- Chargeable: ₹{ticket.chargeable_inr}")
    lines += ["", "**Summary**", "", f"> {_public(ticket.summary, 300)}"]
    if ticket.description.strip():
        lines += ["", "**Description**", "", f"> {_public(ticket.description)}"]
    lines += [
        "",
        (
            "_The ticket in Bolo is the record: notes on it appear here as comments, and "
            "cancelling it closes this issue. Closing this issue does not change the ticket. "
            "This repository is public, so the customer and device serial are left out and "
            "phone numbers, emails, serials and names after a title are masked._"
        ),
    ]
    return "\n".join(lines)


class TicketIssues:
    """Opens, comments on and closes the issue that mirrors each ticket. Never raises."""

    def __init__(
        self,
        records: GapRecords,
        tracker: TicketTracker,
        *,
        per_day: int = 20,
        today: Callable[[], date] = local_today,
        run: Callable[[Callable[[], None]], Any] | None = None,
    ) -> None:
        self._records = records
        self._tracker = tracker
        self._per_day = per_day
        self._today = today
        # One worker keeps a ticket's issue, notes and close in the order they happened.
        self._run = (
            run or ThreadPoolExecutor(max_workers=1, thread_name_prefix="ticket-issues").submit
        )

    def created(self, ticket: Ticket) -> None:
        self._submit(lambda: self._open(ticket))

    def updated(self, ticket_id: str, *, status: str | None, note: str | None) -> None:
        self._submit(lambda: self._update(ticket_id, status, note))

    def _submit(self, job: Callable[[], None]) -> None:
        def safe() -> None:
            try:
                job()
            except Exception:
                logger.exception("could not update the support-ticket issue")

        try:
            self._run(safe)
        except Exception:  # e.g. the executor is shutting down
            logger.exception("could not queue the support-ticket issue")

    def _open(self, ticket: Ticket) -> None:
        if not self._records.claim(ticket.id, {"issue_number": None, "state": "opening"}):
            return  # already mirrored
        if not self._records.take_daily_slot(self._today().isoformat(), self._per_day):
            self._records.put(ticket.id, {"issue_number": None, "state": "daily_limit"})
            return
        number, url = self._tracker.open_issue(
            title_for(ticket), body_for(ticket), [LABEL, priority_label(ticket.priority.value)]
        )
        self._records.put(ticket.id, {"issue_number": number, "issue_url": url, "state": "open"})

    def _update(self, ticket_id: str, status: str | None, note: str | None) -> None:
        record = self._records.get(ticket_id) or {}
        number = record.get("issue_number")
        if not number or record.get("state") == "closed":
            return
        if note:
            self._tracker.comment(int(number), f"Note added to the ticket: {_public(note)}")
        if status == "cancelled":
            self._tracker.comment(int(number), "The ticket was cancelled, so this issue is closed.")
            self._tracker.close(int(number))
            self._records.put(ticket_id, {**record, "state": "closed"})
        elif status and status != "open":
            self._tracker.comment(int(number), f"Ticket status changed to: {_public(status, 40)}")


class MirroredTicketStore:
    """A ticket store that tells TicketIssues about every new ticket, note and cancel."""

    def __init__(self, store: TicketStore, issues: TicketIssues) -> None:
        self._store = store
        self._issues = issues

    def create_ticket(self, data: TicketCreate) -> Ticket:
        ticket = self._store.create_ticket(data)
        self._issues.created(ticket)
        return ticket

    def update_ticket(
        self, ticket_id: str, *, status: str | None = None, note: str | None = None
    ) -> Ticket | None:
        ticket = self._store.update_ticket(ticket_id, status=status, note=note)
        if ticket is not None:
            self._issues.updated(ticket.id, status=status, note=note)
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        return self._store.get_ticket(ticket_id)

    def list_tickets(self) -> list[Ticket]:
        return self._store.list_tickets()

    def log_fault(self, data: DeviceFaultCreate) -> DeviceFault:
        return self._store.log_fault(data)

    def get_fault(self, fault_id: str) -> DeviceFault | None:
        return self._store.get_fault(fault_id)

    def list_faults(self) -> list[DeviceFault]:
        return self._store.list_faults()

    def __getattr__(self, name: str) -> Any:  # anything else a concrete store offers
        return getattr(self._store, name)


class GitHubTicketIssues(GitHubIssues):
    """GitHubIssues plus closing an issue."""

    def close(self, number: int) -> None:
        response = self._client.patch(
            f"/repos/{self._repo}/issues/{number}", json={"state": "closed"}
        )
        response.raise_for_status()


def with_ticket_issues(store: TicketStore, settings: Settings) -> TicketStore:
    """`store`, mirrored to GitHub issues when that is on and GitHub is configured."""
    if not (settings.ticket_issues and settings.github_token and settings.github_repo):
        return store
    if settings.storage_backend == "firestore":
        from voice_agent.firestore_client import make_firestore_client

        records: GapRecords = FirestoreGapRecords(
            make_firestore_client(settings), "ticket_issues", "ticket_issue_days"
        )
    else:
        records = LocalGapRecords(settings.data_dir / "ticket_issues.json")
    tracker = GitHubTicketIssues(settings.github_token, settings.github_repo)
    issues = TicketIssues(records, tracker, per_day=settings.ticket_issues_per_day)
    return MirroredTicketStore(store, issues)
