"""Firestore-backed ticketing store, for hosting where the local disk does not persist."""

from __future__ import annotations

from typing import Any

from google.api_core.exceptions import Conflict
from pydantic import BaseModel

from voice_agent.contracts import DeviceFault, DeviceFaultCreate, Ticket, TicketCreate
from voice_agent.ticketing.store import (
    FAULT_PREFIX,
    TICKET_PREFIX,
    before_seq,
    format_id,
    new_fault,
    new_ticket,
    parse_id,
)

TICKETS = "tickets"
FAULTS = "faults"

_MAX_ATTEMPTS = 20


class FirestoreTicketStore:
    """Implements `contracts.TicketStore` on two Firestore collections.

    The document id is the record id ("TKT-0001"). A new record takes the number after the
    highest one stored and is written with `create`, which fails if that id is already
    taken; then the next number is tried. So ids stay sequential and unique even when
    several server instances write at once, without a separate counter to keep in step.
    """

    def __init__(self, client: Any) -> None:
        self._db = client

    # -- tickets -----------------------------------------------------------

    def create_ticket(self, data: TicketCreate) -> Ticket:
        ticket = new_ticket(data)
        ticket.id = self._create(TICKETS, TICKET_PREFIX, ticket)
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        fields = self._get(TICKETS, TICKET_PREFIX, ticket_id)
        return Ticket(**fields) if fields else None

    def list_tickets(self) -> list[Ticket]:
        return [Ticket(**fields) for fields in self._list(TICKETS)]

    def page_tickets(self, limit: int, before: str | None = None) -> list[Ticket]:
        """Up to `limit` tickets, newest first, older than the ticket with id `before`."""
        return [Ticket(**fields) for fields in self._page(TICKETS, TICKET_PREFIX, limit, before)]

    def update_ticket(
        self, ticket_id: str, *, status: str | None = None, note: str | None = None
    ) -> Ticket | None:
        seq = parse_id(TICKET_PREFIX, ticket_id)
        if seq is None:
            return None
        document = self._db.collection(TICKETS).document(format_id(TICKET_PREFIX, seq))
        snapshot = document.get()
        if not snapshot.exists:
            return None
        stored = dict(snapshot.to_dict())
        if status:
            stored["status"] = status
        if note:
            stored["notes"] = [*stored.get("notes", []), note]
        # Read, then write the whole document: two instances adding a note to the same
        # ticket in the same instant could lose one. Fine for a mock; a real system would
        # use a transaction or ArrayUnion here.
        document.set(stored)
        stored.pop("seq", None)
        return Ticket(**stored, id=snapshot.id)

    # -- device faults -----------------------------------------------------

    def log_fault(self, data: DeviceFaultCreate) -> DeviceFault:
        fault = new_fault(data)
        fault.id = self._create(FAULTS, FAULT_PREFIX, fault)
        return fault

    def get_fault(self, fault_id: str) -> DeviceFault | None:
        fields = self._get(FAULTS, FAULT_PREFIX, fault_id)
        return DeviceFault(**fields) if fields else None

    def list_faults(self) -> list[DeviceFault]:
        return [DeviceFault(**fields) for fields in self._list(FAULTS)]

    def page_faults(self, limit: int, before: str | None = None) -> list[DeviceFault]:
        """Up to `limit` faults, newest first, older than the fault with id `before`."""
        return [DeviceFault(**fields) for fields in self._page(FAULTS, FAULT_PREFIX, limit, before)]

    # -- shared ------------------------------------------------------------

    def _create(self, collection: str, prefix: str, record: BaseModel) -> str:
        col = self._db.collection(collection)
        fields = record.model_dump(mode="json", exclude={"id", "created_at"})
        fields["created_at"] = record.created_at  # type: ignore[attr-defined]  # a real timestamp
        for _ in range(_MAX_ATTEMPTS):
            newest = list(col.order_by("seq", direction="DESCENDING").limit(1).stream())
            seq = int(newest[0].to_dict()["seq"]) + 1 if newest else 1
            record_id = format_id(prefix, seq)
            try:
                col.document(record_id).create({**fields, "seq": seq})
            except Conflict:
                continue  # another writer took this number; take the next one
            return record_id
        raise RuntimeError(f"could not allocate an id in {collection}")

    def _get(self, collection: str, prefix: str, record_id: str) -> dict[str, Any] | None:
        seq = parse_id(prefix, record_id)
        if seq is None:
            return None
        snapshot = self._db.collection(collection).document(format_id(prefix, seq)).get()
        return _fields(snapshot) if snapshot.exists else None

    def _list(self, collection: str) -> list[dict[str, Any]]:
        query = self._db.collection(collection).order_by("seq", direction="DESCENDING")
        return [_fields(snapshot) for snapshot in query.stream()]

    def _page(
        self, collection: str, prefix: str, limit: int, before: str | None
    ) -> list[dict[str, Any]]:
        col = self._db.collection(collection)
        below = before_seq(prefix, before)
        if limit <= 0:
            return []
        if before is None:
            query = col.order_by("seq", direction="DESCENDING").limit(limit)
            return [_fields(snapshot) for snapshot in query.stream()]
        # Records are numbered in a row and never deleted, so the page below a number is
        # read by id: no query cursor, and the cost is about one read per record returned.
        page: list[dict[str, Any]] = []
        for seq in range(below - 1, 0, -1):
            snapshot = col.document(format_id(prefix, seq)).get()
            if snapshot.exists:
                page.append(_fields(snapshot))
                if len(page) == limit:
                    break
        return page


def _fields(snapshot: Any) -> dict[str, Any]:
    fields = dict(snapshot.to_dict())
    fields.pop("seq", None)
    return {**fields, "id": snapshot.id}
