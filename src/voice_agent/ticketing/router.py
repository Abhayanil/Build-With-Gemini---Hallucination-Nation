"""REST routes for the mock ticketing system."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from voice_agent.contracts import DeviceFault, DeviceFaultCreate, Ticket, TicketCreate, TicketStore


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
