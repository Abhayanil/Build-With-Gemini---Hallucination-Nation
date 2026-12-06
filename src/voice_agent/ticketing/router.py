"""REST routes for the mock ticketing system."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from voice_agent.contracts import DeviceFault, DeviceFaultCreate, Ticket, TicketCreate, TicketStore


class TicketUpdate(BaseModel):
    """What may change on a ticket after it is raised: it can be cancelled, and notes added."""

    status: Literal["open", "cancelled"] | None = None
    note: str | None = Field(default=None, min_length=1)


def build_router(store: TicketStore) -> APIRouter:
    # Routes are sync on purpose: FastAPI runs them in its threadpool, so the
    # blocking SQLite calls never stall the event loop that carries live audio.
    router = APIRouter(prefix="/api", tags=["ticketing"])

    @router.post("/tickets", status_code=status.HTTP_201_CREATED)
    def create_ticket(data: TicketCreate) -> Ticket:
        return store.create_ticket(data)

    @router.get("/tickets")
    def list_tickets() -> list[Ticket]:
        return store.list_tickets()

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
    def list_faults() -> list[DeviceFault]:
        return store.list_faults()

    @router.get("/faults/{fault_id}")
    def get_fault(fault_id: str) -> DeviceFault:
        fault = store.get_fault(fault_id)
        if fault is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Device fault {fault_id} not found")
        return fault

    return router
