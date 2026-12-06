import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from voice_agent.contracts import DeviceFault, Ticket, TicketCreate
from voice_agent.ticketing import SqliteTicketStore, build_router
from voice_agent.ticketing.firestore_store import FirestoreTicketStore
from voice_agent.ticketing.router import DEFAULT_PAGE, MAX_PAGE, NEXT_CURSOR_HEADER

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/fake_firestore.py
from fake_firestore import FakeFirestore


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


# -- paging ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("route", "body", "prefix"),
    [
        ("/api/tickets", {"summary": "s"}, "TKT"),
        ("/api/faults", {"device_id": "d", "description": "x"}, "FLT"),
    ],
)
def test_list_routes_are_paged_newest_first(
    client: TestClient, route: str, body: dict[str, str], prefix: str
) -> None:
    for _ in range(5):
        client.post(route, json=body)

    first = client.get(route, params={"limit": 2})
    assert [r["id"] for r in first.json()] == [f"{prefix}-0005", f"{prefix}-0004"]
    cursor = first.headers[NEXT_CURSOR_HEADER]
    assert cursor == f"{prefix}-0004"

    second = client.get(route, params={"limit": 2, "before": cursor})
    assert [r["id"] for r in second.json()] == [f"{prefix}-0003", f"{prefix}-0002"]

    last = client.get(route, params={"limit": 2, "before": second.headers[NEXT_CURSOR_HEADER]})
    assert [r["id"] for r in last.json()] == [f"{prefix}-0001"]
    assert NEXT_CURSOR_HEADER not in last.headers  # nothing older: no next page


def test_a_page_that_ends_at_the_oldest_record_has_no_next_page(client: TestClient) -> None:
    for _ in range(2):
        client.post("/api/tickets", json={"summary": "s"})
    response = client.get("/api/tickets", params={"limit": 2})
    assert len(response.json()) == 2 and NEXT_CURSOR_HEADER not in response.headers


def test_list_without_a_limit_returns_at_most_the_default_page(client: TestClient) -> None:
    for _ in range(DEFAULT_PAGE + 3):
        client.post("/api/faults", json={"device_id": "d", "description": "x"})
    response = client.get("/api/faults")
    assert len(response.json()) == DEFAULT_PAGE
    assert response.headers[NEXT_CURSOR_HEADER] == "FLT-0004"


@pytest.mark.parametrize("limit", [0, -1, MAX_PAGE + 1, "many"])
def test_page_size_outside_the_allowed_range_is_refused(client: TestClient, limit: object) -> None:
    assert client.get("/api/tickets", params={"limit": limit}).status_code == 422


@pytest.mark.parametrize("before", ["nonsense", "FLT-0001", "TKT-", "TKT-1; DROP TABLE tickets"])
def test_a_cursor_that_is_not_a_ticket_id_is_refused(client: TestClient, before: str) -> None:
    client.post("/api/tickets", json={"summary": "s"})
    assert client.get("/api/tickets", params={"before": before}).status_code == 400
    assert len(client.get("/api/tickets").json()) == 1  # and nothing was harmed


def test_a_store_without_paging_is_paged_by_the_router() -> None:
    class ListOnly:
        """Only what `contracts.TicketStore` promises: no page_tickets."""

        def __init__(self, inner: SqliteTicketStore) -> None:
            self.list_tickets = inner.list_tickets

    inner = SqliteTicketStore()
    for i in range(3):
        inner.create_ticket(TicketCreate(summary=f"t{i}"))
    app = FastAPI()
    app.include_router(build_router(ListOnly(inner)))  # type: ignore[arg-type]
    with TestClient(app) as listing:
        first = listing.get("/api/tickets", params={"limit": 2})
        assert [t["id"] for t in first.json()] == ["TKT-0003", "TKT-0002"]
        rest = listing.get("/api/tickets", params={"before": first.headers[NEXT_CURSOR_HEADER]})
        assert [t["id"] for t in rest.json()] == ["TKT-0001"]
        assert listing.get("/api/tickets", params={"before": "TKT-0099"}).status_code == 400
    inner.close()


def test_firestore_store_pages_the_same_way() -> None:
    store = FirestoreTicketStore(FakeFirestore())
    for i in range(5):
        store.create_ticket(TicketCreate(summary=f"t{i}"))
    assert [t.id for t in store.page_tickets(2)] == ["TKT-0005", "TKT-0004"]
    assert [t.id for t in store.page_tickets(2, "TKT-0004")] == ["TKT-0003", "TKT-0002"]
    assert [t.id for t in store.page_tickets(9, "TKT-0002")] == ["TKT-0001"]
    assert store.page_tickets(2, "TKT-0001") == [] and store.page_faults(2) == []
    with pytest.raises(ValueError):
        store.page_tickets(2, "FLT-0001")
