"""REST routes for the mock ticketing system."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from voice_agent.contracts import DeviceFault, DeviceFaultCreate, Ticket, TicketCreate, TicketStore


class TicketUpdate(BaseModel):
    """What may change on a ticket after it is raised: it can be cancelled, and notes added."""

    status: Literal["open", "cancelled"] | None = None
    note: str | None = Field(default=None, min_length=1)


# List routes return one page. The page size a client may ask for is capped, so one request
# can never pull the whole table.
DEFAULT_PAGE = 50
MAX_PAGE = 200
NEXT_CURSOR_HEADER = "X-Next-Cursor"

PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE, description="Records per page.")]
Before = Annotated[
    str | None,
    Query(description=f"Return records older than this id (the {NEXT_CURSOR_HEADER} value)."),
]


def _page(
    store: TicketStore, kind: str, limit: int, before: str | None, response: Response
) -> list[Any]:
    """One page of tickets or faults, newest first.

    One record more than the page is read: if it exists there is a next page, and the
    response says so in a header with the id to pass as `before`. The body stays a plain
    JSON list, as it was before the routes were paged.
    """
    pager: Callable[[int, str | None], list[Any]] | None = getattr(store, f"page_{kind}", None)
    try:
        if pager is not None:
            records = pager(limit + 1, before)
        else:
            # A store without paging (a test double, say): page its full list here.
            records = getattr(store, f"list_{kind}")()
            if before is not None:
                ids = [record.id for record in records]
                if before not in ids:
                    raise ValueError(before)
                records = records[ids.index(before) + 1 :]
    except ValueError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "'before' is not the id of a record in this list"
        ) from None
    if len(records) > limit:
        records = records[:limit]
        response.headers[NEXT_CURSOR_HEADER] = records[-1].id
    return records


def build_router(store: TicketStore) -> APIRouter:
    # Routes are sync on purpose: FastAPI runs them in its threadpool, so the
    # blocking SQLite calls never stall the event loop that carries live audio.
    router = APIRouter(prefix="/api", tags=["ticketing"])

    @router.post("/tickets", status_code=status.HTTP_201_CREATED)
    def create_ticket(data: TicketCreate) -> Ticket:
        return store.create_ticket(data)

    @router.get("/tickets")
    def list_tickets(
        response: Response, limit: PageSize = DEFAULT_PAGE, before: Before = None
    ) -> list[Ticket]:
        return _page(store, "tickets", limit, before, response)

    @router.get("/tickets/{ticket_id}")
    def get_ticket(ticket_id: str) -> Ticket:
        ticket = store.get_ticket(ticket_id)
        if ticket is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Ticket {ticket_id} not found")
        return ticket

    @router.patch("/tickets/{ticket_id}")
    def update_ticket(ticket_id: str, change: TicketUpdate) -> Ticket:
        ticket = store.update_ticket(ticket_id, status=change.status, note=change.note)
        if ticket is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Ticket {ticket_id} not found")
        return ticket

    @router.post("/faults", status_code=status.HTTP_201_CREATED)
    def log_fault(data: DeviceFaultCreate) -> DeviceFault:
        return store.log_fault(data)

    @router.get("/faults")
    def list_faults(
        response: Response, limit: PageSize = DEFAULT_PAGE, before: Before = None
    ) -> list[DeviceFault]:
        return _page(store, "faults", limit, before, response)

    @router.get("/faults/{fault_id}")
    def get_fault(fault_id: str) -> DeviceFault:
        fault = store.get_fault(fault_id)
        if fault is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Device fault {fault_id} not found")
        return fault

    return router
