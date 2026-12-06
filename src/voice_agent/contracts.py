"""Shared data models and interfaces.

Every component (knowledge base, ticketing, live bridge) codes against this
module and never imports another component's internals. Change this file only
deliberately: it is the seam between the parts.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

# One exact value of an entry (a price, a number of months, a fault code), as typed in OKF.
FactValue = bool | int | float | str

# --------------------------------------------------------------------------
# Knowledge base
# --------------------------------------------------------------------------


class EntryStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    RETIRED = "retired"


class SourceType(StrEnum):
    """Where an entry's knowledge originally came from."""

    DOCUMENT = "document"
    TICKET = "ticket"
    WIKI = "wiki"
    CHAT = "chat"


class KnowledgeEntry(BaseModel):
    """One Open Knowledge Format entry: a Markdown file with YAML front matter."""

    id: str = Field(description="Stable slug, unique across the knowledge base")
    title: str
    version: str = Field(description="Entry version, e.g. '1.2.0'")
    status: EntryStatus
    language: str = Field(default="en", description="BCP-47 code of the source text")
    category: str = Field(description="e.g. product, pricing, scheme, troubleshooting")
    source_type: SourceType = SourceType.DOCUMENT
    source_ref: str | None = Field(
        default=None, description="Id or link in the origin system, e.g. 'TKT-2291'"
    )
    tags: list[str] = Field(default_factory=list)
    owner: str = Field(description="Person or team accountable for the content")
    approved_by: str | None = None
    updated: str = Field(description="ISO date of the last approved change")
    effective_from: str | None = Field(
        default=None, description="ISO date the entry starts to apply; unset means always"
    )
    effective_to: str | None = Field(
        default=None, description="Last ISO date the entry applies; unset means no end"
    )
    facts: dict[str, FactValue] = Field(
        default_factory=dict, description="Exact values by key, e.g. {'list_price_inr': 38000}"
    )
    fact_units: dict[str, str] = Field(
        default_factory=dict, description="Unit of a fact, by the same key, where it has one"
    )
    body: str = Field(description="Markdown body")
    path: str = Field(description="Path relative to the repository root")


class RetrievedChunk(BaseModel):
    """A passage returned by retrieval, carrying its provenance."""

    entry_id: str
    title: str
    version: str
    category: str
    source_type: str = SourceType.DOCUMENT.value
    source_ref: str = ""
    effective_from: str | None = Field(
        default=None, description="ISO date the entry starts to apply; None means always"
    )
    effective_to: str | None = Field(
        default=None, description="Last ISO date the entry applies; None means no end"
    )
    facts: dict[str, FactValue] = Field(
        default_factory=dict,
        description="The entry's exact values, typed. Code that decides reads these, not the text",
    )
    fact_units: dict[str, str] = Field(default_factory=dict)
    text: str
    score: float = Field(description="Similarity in [0, 1]; higher is closer")
    path: str


class Source(BaseModel):
    """Citation attached to every spoken answer."""

    entry_id: str
    title: str
    version: str
    path: str
    source_type: str = SourceType.DOCUMENT.value
    source_ref: str = ""
    # The entry's effective window, so the listener can be shown "valid until 31 Dec 2026".
    effective_from: str | None = None
    effective_to: str | None = None
    # The entry's exact values, for code in this process. Left out of `model_dump`, so they
    # reach neither the Live model's tool result nor the browser: only the verified answer
    # text may be spoken, and these facts were not checked against the question.
    facts: dict[str, FactValue] = Field(default_factory=dict, exclude=True)


class ContentGap(BaseModel):
    id: str
    question: str
    language: str
    session_id: str | None = None
    created_at: datetime


class TipDraft(BaseModel):
    """A spoken tip captured as a draft entry awaiting human review."""

    id: str
    text: str
    language: str
    session_id: str | None = None
    path: str = Field(description="Draft file written under knowledge/drafts/")
    created_at: datetime


@runtime_checkable
class KnowledgeBase(Protocol):
    def search(
        self,
        query: str,
        *,
        top_k: int = 4,
        category: str | None = None,
        whole_entries: bool = False,
        as_of: date | None = None,
    ) -> list[RetrievedChunk]:
        """Return passages from APPROVED entries only, best first.

        Only entries in force on `as_of` are searched; None means today in India.

        With `whole_entries`, the best `top_k` passages are widened to the full text of
        the entries they come from: one result per entry, scored by its best passage.
        """
        ...

    def log_gap(
        self, question: str, *, language: str, session_id: str | None = None
    ) -> ContentGap: ...

    def capture_tip(
        self, text: str, *, language: str, session_id: str | None = None
    ) -> TipDraft: ...


# --------------------------------------------------------------------------
# Mock ticketing system
# --------------------------------------------------------------------------


class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TicketCreate(BaseModel):
    summary: str
    description: str = ""
    customer: str | None = None
    priority: Priority = Priority.MEDIUM
    session_id: str | None = None
    # Set when a workflow raises the ticket (see voice_agent/workflows); unset otherwise.
    asset_serial: str | None = None
    fault_id: str | None = None
    plan_id: str | None = None
    chargeable_inr: int | None = None


class Ticket(TicketCreate):
    id: str = Field(description="e.g. 'TKT-0001'")
    status: str = Field(default="open", description="open or cancelled")
    notes: list[str] = Field(default_factory=list, description="Appended, never edited")
    created_at: datetime


class DeviceFaultCreate(BaseModel):
    device_id: str
    fault_code: str | None = None
    description: str
    location: str | None = None
    session_id: str | None = None


class DeviceFault(DeviceFaultCreate):
    id: str = Field(description="e.g. 'FLT-0001'")
    status: str = "logged"
    created_at: datetime


@runtime_checkable
class TicketStore(Protocol):
    def create_ticket(self, data: TicketCreate) -> Ticket: ...
    def get_ticket(self, ticket_id: str) -> Ticket | None: ...
    def list_tickets(self) -> list[Ticket]: ...
    def update_ticket(
        self, ticket_id: str, *, status: str | None = None, note: str | None = None
    ) -> Ticket | None:
        """Change a ticket's status and/or append a note. Tickets are never deleted.

        Returns the updated ticket, or None if there is no such ticket.
        """
        ...

    def log_fault(self, data: DeviceFaultCreate) -> DeviceFault: ...
    def get_fault(self, fault_id: str) -> DeviceFault | None: ...
    def list_faults(self) -> list[DeviceFault]: ...


# --------------------------------------------------------------------------
# Grounded answering (synthesise, then verify, before anything is spoken)
# --------------------------------------------------------------------------


class GroundedAnswer(BaseModel):
    """Result of the answer pipeline handed back to the Live model as a tool result."""

    answered: bool = Field(description="False means the agent must say it does not know")
    answer: str = Field(default="", description="Verified answer text, in English")
    sources: list[Source] = Field(default_factory=list)
    reason: str = Field(default="", description="Why it was not answered, when answered=False")
    failed: bool = Field(
        default=False,
        description="True when the lookup itself broke, so nothing was checked: not a gap",
    )


@runtime_checkable
class TextModel(Protocol):
    """Minimal text-generation seam so answering can be tested without the network."""

    async def generate_json(self, prompt: str, *, schema: dict[str, Any]) -> dict[str, Any]: ...
