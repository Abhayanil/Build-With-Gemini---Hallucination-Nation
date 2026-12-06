from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fake_firestore import FakeFirestore
from voice_agent.contracts import (
    DeviceFaultCreate,
    KnowledgeBase,
    Priority,
    TicketCreate,
    TicketStore,
)
from voice_agent.kb import HashingEmbedder
from voice_agent.kb.knowledge_base import FirestoreRecordsKnowledgeBase
from voice_agent.ticketing.firestore_store import FirestoreTicketStore


def test_ticket_store_implements_the_contract() -> None:
    assert isinstance(FirestoreTicketStore(FakeFirestore()), TicketStore)


def test_ids_are_sequential_and_independent_per_kind() -> None:
    store = FirestoreTicketStore(FakeFirestore())
    tickets = [store.create_ticket(TicketCreate(summary=f"t{i}")).id for i in range(3)]
    faults = [
        store.log_fault(DeviceFaultCreate(device_id="P12-1", description=f"f{i}")).id
        for i in range(2)
    ]
    assert tickets == ["TKT-0001", "TKT-0002", "TKT-0003"]
    assert faults == ["FLT-0001", "FLT-0002"]


def test_ticket_round_trip_keeps_every_field() -> None:
    store = FirestoreTicketStore(FakeFirestore())
    created = store.create_ticket(
        TicketCreate(
            summary="Printer jam",
            description="E-310 after paper change",
            customer="Asha Clinic",
            priority=Priority.HIGH,
            session_id="sess-1",
        )
    )
    assert store.get_ticket(created.id) == created
    assert store.get_ticket("TKT-1") == created
    assert store.get_ticket("TKT-9999") is None
    assert store.get_ticket("nonsense") is None


def test_fault_round_trip_and_newest_first_listing() -> None:
    store = FirestoreTicketStore(FakeFirestore())
    first = store.log_fault(DeviceFaultCreate(device_id="P12-1", description="lead off"))
    second = store.log_fault(
        DeviceFaultCreate(
            device_id="P12-2", fault_code="E-204", description="hot battery", location="Hubli"
        )
    )
    assert store.get_fault(second.id) == second
    assert store.list_faults() == [second, first]
    assert store.list_tickets() == []


def test_concurrent_writers_never_share_an_id() -> None:
    store = FirestoreTicketStore(FakeFirestore())
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(
            pool.map(lambda i: store.create_ticket(TicketCreate(summary=f"t{i}")).id, range(40))
        )
    assert sorted(ids) == [f"TKT-{n:04d}" for n in range(1, 41)]


def test_gaps_and_tips_go_to_firestore_not_to_disk(tmp_path: Path) -> None:
    db = FakeFirestore()
    kb = FirestoreRecordsKnowledgeBase(
        tmp_path / "knowledge", tmp_path / "data", HashingEmbedder(), db
    )
    assert isinstance(kb, KnowledgeBase)

    gap = kb.log_gap("What is the AMC price?", language="hi", session_id="sess-1")
    tip = kb.capture_tip("Dry the cable before storing it.", language="en", session_id="sess-1")

    assert db.data["gaps"][gap.id]["question"] == "What is the AMC price?"
    stored_tip = db.data["tips"][tip.id]
    assert stored_tip["text"] == "Dry the cable before storing it."
    assert stored_tip["status"] == "draft"
    assert tip.path == f"firestore:tips/{tip.id}"
    assert not (tmp_path / "data" / "gaps.jsonl").exists()
    assert not (tmp_path / "knowledge" / "drafts").exists()


def test_a_ticket_can_be_cancelled_and_noted() -> None:
    store = FirestoreTicketStore(FakeFirestore())
    created = store.create_ticket(TicketCreate(summary="s", asset_serial="P12-483901"))

    store.update_ticket(created.id, note="visit not booked")
    updated = store.update_ticket(created.id, status="cancelled", note="plan failed")

    assert updated == store.get_ticket(created.id)
    assert (updated.status, updated.notes) == ("cancelled", ["visit not booked", "plan failed"])
    assert updated.asset_serial == "P12-483901" and updated.created_at == created.created_at
    assert store.create_ticket(TicketCreate(summary="next")).id == "TKT-0002"  # seq is kept
    assert store.update_ticket("TKT-9999", note="x") is None
