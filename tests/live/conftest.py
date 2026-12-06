"""Fakes shared by the live bridge tests. No network, no API key."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from voice_agent.contracts import (
    ContentGap,
    DeviceFault,
    DeviceFaultCreate,
    RetrievedChunk,
    Ticket,
    TicketCreate,
    TipDraft,
)

NOW = datetime(2026, 12, 5, tzinfo=UTC)


def chunk(
    entry_id: str = "returns-policy", score: float = 0.9, text: str = "", **fields: Any
) -> RetrievedChunk:
    """A retrieved passage; `fields` takes effective_from, effective_to, facts, fact_units."""
    return RetrievedChunk(
        **fields,
        entry_id=entry_id,
        title=entry_id.replace("-", " ").title(),
        version="1.2.0",
        category="policy",
        text=text or "Returns are accepted within 30 days.",
        score=score,
        path=f"knowledge/entries/policy/{entry_id}.md",
    )


class FakeKB:
    def __init__(self, chunks: list[RetrievedChunk] | None = None) -> None:
        self.chunks = chunks or []
        # Passages served instead when a search asks for that day (ISO date).
        self.on_day: dict[str, list[RetrievedChunk]] = {}
        self.searched_days: list[date | None] = []
        self.gaps: list[tuple[str, str, str | None]] = []
        self.tips: list[tuple[str, str, str | None]] = []

    def search(
        self,
        query: str,
        *,
        top_k: int = 4,
        category: str | None = None,
        whole_entries: bool = False,
        as_of: date | None = None,
    ) -> list[RetrievedChunk]:
        self.whole_entries = whole_entries
        self.searched_days.append(as_of)
        chunks = self.on_day.get(as_of.isoformat(), self.chunks) if as_of else self.chunks
        return chunks[:top_k]

    def log_gap(self, question: str, *, language: str, session_id: str | None = None) -> ContentGap:
        self.gaps.append((question, language, session_id))
        return ContentGap(
            id="gap-1", question=question, language=language, session_id=session_id, created_at=NOW
        )

    def capture_tip(self, text: str, *, language: str, session_id: str | None = None) -> TipDraft:
        self.tips.append((text, language, session_id))
        return TipDraft(
            id="tip-1",
            text=text,
            language=language,
            session_id=session_id,
            path="knowledge/drafts/tip-1.md",
            created_at=NOW,
        )


class FakeTickets:
    def __init__(self) -> None:
        self.tickets: list[Ticket] = []
        self.faults: list[DeviceFault] = []

    def create_ticket(self, data: TicketCreate) -> Ticket:
        ticket = Ticket(id=f"TKT-{len(self.tickets) + 1:04d}", created_at=NOW, **data.model_dump())
        self.tickets.append(ticket)
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        return next((t for t in self.tickets if t.id == ticket_id), None)

    def list_tickets(self) -> list[Ticket]:
        return list(self.tickets)

    def update_ticket(
        self, ticket_id: str, *, status: str | None = None, note: str | None = None
    ) -> Ticket | None:
        ticket = self.get_ticket(ticket_id)
        if ticket is not None:
            ticket.status = status or ticket.status
            if note:
                ticket.notes.append(note)
        return ticket

    def log_fault(self, data: DeviceFaultCreate) -> DeviceFault:
        fault = DeviceFault(
            id=f"FLT-{len(self.faults) + 1:04d}", created_at=NOW, **data.model_dump()
        )
        self.faults.append(fault)
        return fault

    def get_fault(self, fault_id: str) -> DeviceFault | None:
        return next((f for f in self.faults if f.id == fault_id), None)

    def list_faults(self) -> list[DeviceFault]:
        return list(self.faults)


class FakeTextModel:
    """Returns queued JSON replies in order and records the prompts it was given."""

    def __init__(self, *replies: dict[str, Any] | Exception) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    async def generate_json(self, prompt: str, *, schema: dict[str, Any]) -> dict[str, Any]:
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


DRAFT_OK = {
    "answerable": True,
    "answer": "Returns are accepted within 30 days.",
    "used_passage_ids": ["P1"],
}
VERIFIED = {"supported": True, "unsupported_claims": []}


@pytest.fixture
def kb() -> FakeKB:
    return FakeKB([chunk()])


@pytest.fixture
def tickets() -> FakeTickets:
    return FakeTickets()
