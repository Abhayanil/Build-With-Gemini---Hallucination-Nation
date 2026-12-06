"""Workflow records behave the same on SQLite and on Firestore (an in-memory stand-in)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_firestore import FakeFirestore
from voice_agent.config import Settings
from voice_agent.contracts import TicketStore
from voice_agent.ticketing import SqliteTicketStore
from voice_agent.ticketing.firestore_store import FirestoreTicketStore
from voice_agent.workflows import build_plan_engine, build_workflow_router
from voice_agent.workflows.docstore import (
    DocStore,
    FirestoreDocStore,
    SqliteDocStore,
    create_numbered,
)
from voice_agent.workflows.engine import PlanEngine
from voice_agent.workflows.facts import load_facts

KNOWLEDGE = Path(__file__).resolve().parents[1] / "knowledge"
NOON = datetime(2026, 12, 6, 6, 30, tzinfo=UTC)
VISIT = {"serial": "P12-483915", "fault_code": "E-204", "symptom": "battery overheating"}


@pytest.fixture(params=["sqlite", "firestore"])
def backend(request: pytest.FixtureRequest) -> tuple[TicketStore, DocStore]:
    if request.param == "sqlite":
        return SqliteTicketStore(), SqliteDocStore()
    db = FakeFirestore()
    return FirestoreTicketStore(db), FirestoreDocStore(db)


@pytest.fixture
def store(backend: tuple[TicketStore, DocStore]) -> DocStore:
    return backend[1]


@pytest.fixture
def engine(backend: tuple[TicketStore, DocStore]) -> PlanEngine:
    return PlanEngine(backend[0], backend[1], load_facts(KNOWLEDGE), clock=lambda: NOON)


def test_create_refuses_an_id_that_is_taken(store: DocStore) -> None:
    assert store.create("things", "a", {"n": 1}) is True
    assert store.create("things", "a", {"n": 2}) is False
    assert store.get("things", "a") == {"n": 1}
    assert store.create("other", "a", {"n": 3}) is True  # ids are per collection


def test_put_get_delete_and_list_in_id_order(store: DocStore) -> None:
    store.put("things", "b", {"n": 2, "tags": ["x"], "none": None})
    store.put("things", "a", {"n": 1})
    store.put("things", "a", {"n": 10})

    assert store.list("things") == [("a", {"n": 10}), ("b", {"n": 2, "tags": ["x"], "none": None})]
    store.delete("things", "a")
    store.delete("things", "never-there")
    assert store.get("things", "a") is None and store.list("empty") == []


def test_numbered_ids_are_sequential_and_never_shared(store: DocStore) -> None:
    assert create_numbered(store, "visits", "VIS", {"n": 0}) == "VIS-0001"
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda n: create_numbered(store, "visits", "VIS", {"n": n}), range(30)))

    assert sorted([*ids, "VIS-0001"]) == [f"VIS-{n:04d}" for n in range(1, 32)]
    assert store.get("visits", "VIS-0001") == {"n": 0, "id": "VIS-0001"}


def test_a_whole_plan_runs_and_is_idempotent_on_either_backend(engine: PlanEngine) -> None:
    view = engine.propose("fault_to_visit", VISIT, session_id="s1")

    first = engine.execute(view["plan_id"], confirmation="yes")
    second = engine.execute(view["plan_id"], confirmation="yes")

    assert first["status"] == "done" and second == first
    assert [r.get("ref") for r in first["results"]] == [
        "FLT-0001",
        None,
        "TKT-0001",
        "RSV-0001",
        "VIS-0001",
        "NTF-0001",
    ]
    assert engine.status("TKT-0001")["status"] == "open"
    assert engine.audit.verify(view["plan_id"]) and len(engine.audit.events(view["plan_id"])) == 14


def test_a_failed_plan_is_undone_on_either_backend(engine: PlanEngine) -> None:
    def no_gateway(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise RuntimeError("gateway down")

    engine.ops.queue_message = no_gateway  # type: ignore[method-assign]
    view = engine.propose("fault_to_visit", VISIT, session_id="s1")

    outcome = engine.execute(view["plan_id"], confirmation="yes")

    assert outcome["status"] == "failed"
    assert engine.status("TKT-0001")["status"] == "cancelled"
    assert engine.status("RSV-0001")["status"] == "released"
    assert engine.status("VIS-0001")["status"] == "cancelled"
    # The released slot and unit are free again for the next plan.
    del engine.ops.queue_message  # type: ignore[attr-defined]
    retry = engine.propose("fault_to_visit", VISIT, session_id="s2")
    done = engine.execute(retry["plan_id"], confirmation="yes")
    assert done["status"] == "done"
    assert done["results"][4]["detail"] == "Monday 7 December morning, 10 to 12"


def test_a_return_waits_for_approval_then_runs_on_either_backend(engine: PlanEngine) -> None:
    from voice_agent.workflows.roles import DEMO_APPROVER

    refund = {"serial": "P12-700118", "reason": "unwanted", "sealed_box": True}
    view = engine.propose("rma", refund, session_id="s1")

    waiting = engine.execute(view["plan_id"], confirmation="yes")
    assert waiting["status"] == "pending_approval" and engine.status("TKT-0001") is None
    assert [item["plan_id"] for item in engine.pending_approvals()] == [view["plan_id"]]

    done = engine.approve(view["plan_id"], approver=DEMO_APPROVER)
    assert done["status"] == "done" and engine.status("RMA-0001")["status"] == "open"
    assert engine.status("PCK-0001")["kind"] == "pickup"
    assert engine.audit.verify(view["plan_id"]) and engine.pending_approvals() == []


def test_an_order_and_the_later_sweep_work_on_either_backend(
    backend: tuple[TicketStore, DocStore],
) -> None:
    from datetime import timedelta

    now = [NOON]
    engine = PlanEngine(backend[0], backend[1], load_facts(KNOWLEDGE), clock=lambda: now[0])
    order = {"clinic_id": "CLN-001", "items": [{"part_number": "TP-80", "qty": 3}]}
    placed = engine.execute(
        engine.propose("consumables_reorder", order, session_id="s1")["plan_id"],
        confirmation="yes",
    )
    visit = engine.execute(
        engine.propose("fault_to_visit", VISIT, session_id="s1")["plan_id"], confirmation="yes"
    )
    assert placed["status"] == visit["status"] == "done"
    assert engine.status("ORD-0001")["status"] == "placed"

    assert engine.sweep()["messages_sent"] == ["NTF-0001", "NTF-0002"]
    now[0] += timedelta(hours=72)
    # The visit's battery hold runs out; the order's allocation does not.
    assert engine.sweep()["holds_expired"] == ["RSV-0002"]
    assert engine.status("RSV-0001")["status"] == "held"
    assert engine.status("RSV-0002")["status"] == "expired"


def test_a_store_seeded_before_the_new_demo_rows_gains_them_and_keeps_its_own(
    store: DocStore,
) -> None:
    from voice_agent.workflows.backends import OpsBackends

    # As an earlier version left it: its own clinic row, no seed marker, no return stock.
    store.create(
        "clinics", "CLN-001", {"id": "CLN-001", "name": "Renamed", "phone": "x", "region": "hubli"}
    )

    ops = OpsBackends(store)

    assert ops.clinic("CLN-001").name == "Renamed"  # never overwritten
    assert ops.asset("P12-700118") is not None and ops.free_units("pulsekit-p12") == {"blr": 2}
    assert store.get("meta", "seed") == {"version": 2}


def test_firestore_collections_are_prefixed() -> None:
    db = FakeFirestore()
    FirestoreDocStore(db).put("plans", "PLN-0001", {"status": "collecting"})
    assert list(db.data) == ["ops_plans"]


def test_the_engine_for_local_settings_keeps_its_records_in_the_data_directory(
    tmp_path: Path,
) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", knowledge_dir=KNOWLEDGE)
    tickets = SqliteTicketStore()

    first = build_plan_engine(settings, tickets)
    view = first.propose("fault_to_visit", {"symptom": "x"}, session_id="s1")

    assert (tmp_path / "data" / "workflows.db").is_file()
    # A restart finds the plan again.
    assert build_plan_engine(settings, tickets).get(view["plan_id"])["status"] == "collecting"


def test_rest_routes_show_a_plan_its_audit_trail_and_any_status(engine: PlanEngine) -> None:
    app = FastAPI()
    app.include_router(build_workflow_router(engine))
    view = engine.propose("fault_to_visit", VISIT, session_id="s1")
    engine.execute(view["plan_id"], confirmation="yes")

    with TestClient(app) as client:
        plan = client.get(f"/api/plans/{view['plan_id']}").json()
        audit = client.get("/api/audit", params={"plan_id": view["plan_id"]}).json()
        visit = client.get("/api/status/VIS-0001").json()
        missing = [
            client.get(path).status_code
            for path in ("/api/plans/PLN-9999", "/api/audit?plan_id=PLN-9999", "/api/status/X-1")
        ]
        # A plan can be read here but never run: that needs the session's confirmation gate.
        no_execute = client.post(f"/api/plans/{view['plan_id']}/execute").status_code

    assert plan["status"] == "done" and plan["workflow"] == "fault_to_visit"
    assert audit["intact"] is True and audit["events"][0]["event"] == "proposed"
    assert visit["kind"] == "visit" and missing == [404, 404, 404]
    assert no_execute in (404, 405)
