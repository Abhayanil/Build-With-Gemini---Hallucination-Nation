from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from voice_agent.contracts import DeviceFault, Ticket
from voice_agent.ticketing import SqliteTicketStore, build_router


@pytest.fixture
def client() -> Iterator[TestClient]:
    store = SqliteTicketStore()
    app = FastAPI()
    app.include_router(build_router(store))
    with TestClient(app) as test_client:
        yield test_client
    store.close()


def test_create_ticket_returns_201_and_the_ticket(client: TestClient) -> None:
    response = client.post(
        "/api/tickets",
        json={"summary": "Card reader offline", "customer": "Asha Stores", "priority": "high"},
    )
    assert response.status_code == 201
    ticket = Ticket.model_validate(response.json())
    assert ticket.id == "TKT-0001"
    assert (ticket.summary, ticket.customer, ticket.priority) == (
        "Card reader offline",
        "Asha Stores",
        "high",
    )
    assert ticket.status == "open"


def test_get_ticket(client: TestClient) -> None:
    created = client.post("/api/tickets", json={"summary": "s"}).json()
    response = client.get(f"/api/tickets/{created['id']}")
    assert response.status_code == 200
    assert response.json() == created


def test_list_tickets_newest_first(client: TestClient) -> None:
    assert client.get("/api/tickets").json() == []
    for i in range(3):
        client.post("/api/tickets", json={"summary": f"t{i}"})
    response = client.get("/api/tickets")
    assert response.status_code == 200
    assert [t["id"] for t in response.json()] == ["TKT-0003", "TKT-0002", "TKT-0001"]


def test_get_missing_ticket_is_404(client: TestClient) -> None:
    assert client.get("/api/tickets/TKT-9999").status_code == 404
    assert client.get("/api/tickets/nonsense").status_code == 404


@pytest.mark.parametrize(
    "body",
    [{}, {"description": "no summary"}, {"summary": "s", "priority": "urgent"}],
)
def test_invalid_ticket_is_422(client: TestClient, body: dict[str, str]) -> None:
    assert client.post("/api/tickets", json=body).status_code == 422
    assert client.get("/api/tickets").json() == []


def test_log_fault_returns_201_and_the_fault(client: TestClient) -> None:
    response = client.post(
        "/api/faults",
        json={"device_id": "POS-42", "fault_code": "E17", "description": "Printer jam"},
    )
    assert response.status_code == 201
    fault = DeviceFault.model_validate(response.json())
    assert fault.id == "FLT-0001"
    assert (fault.device_id, fault.fault_code, fault.location) == ("POS-42", "E17", None)
    assert fault.status == "logged"


def test_get_fault(client: TestClient) -> None:
    created = client.post("/api/faults", json={"device_id": "d", "description": "x"}).json()
    response = client.get(f"/api/faults/{created['id']}")
    assert response.status_code == 200
    assert response.json() == created


def test_list_faults_newest_first(client: TestClient) -> None:
    assert client.get("/api/faults").json() == []
    for i in range(3):
        client.post("/api/faults", json={"device_id": "d", "description": f"f{i}"})
    response = client.get("/api/faults")
    assert response.status_code == 200
    assert [f["id"] for f in response.json()] == ["FLT-0003", "FLT-0002", "FLT-0001"]


def test_get_missing_fault_is_404(client: TestClient) -> None:
    assert client.get("/api/faults/FLT-9999").status_code == 404
    # A ticket id must not resolve on the faults route.
    client.post("/api/tickets", json={"summary": "s"})
    assert client.get("/api/faults/TKT-0001").status_code == 404


@pytest.mark.parametrize("body", [{}, {"device_id": "d"}, {"description": "no device"}])
def test_invalid_fault_is_422(client: TestClient, body: dict[str, str]) -> None:
    assert client.post("/api/faults", json=body).status_code == 422
    assert client.get("/api/faults").json() == []


def test_patch_cancels_a_ticket_and_adds_a_note(client: TestClient) -> None:
    created = client.post("/api/tickets", json={"summary": "s"}).json()

    response = client.patch(
        f"/api/tickets/{created['id']}", json={"status": "cancelled", "note": "raised twice"}
    )

    assert response.status_code == 200
    ticket = Ticket(**response.json())
    assert (ticket.status, ticket.notes) == ("cancelled", ["raised twice"])
    assert client.get(f"/api/tickets/{created['id']}").json()["status"] == "cancelled"
    assert client.patch("/api/tickets/TKT-9999", json={"note": "x"}).status_code == 404
    assert (
        client.patch(f"/api/tickets/{created['id']}", json={"status": "deleted"}).status_code == 422
    )
