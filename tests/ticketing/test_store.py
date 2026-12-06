from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from voice_agent.config import Settings
from voice_agent.contracts import DeviceFaultCreate, Priority, TicketCreate, TicketStore
from voice_agent.ticketing import SqliteTicketStore, build_ticket_store


def test_implements_the_contract() -> None:
    assert isinstance(SqliteTicketStore(), TicketStore)


def test_ticket_ids_are_sequential() -> None:
    store = SqliteTicketStore()
    ids = [store.create_ticket(TicketCreate(summary=f"t{i}")).id for i in range(3)]
    assert ids == ["TKT-0001", "TKT-0002", "TKT-0003"]


def test_fault_ids_are_sequential_and_independent_of_tickets() -> None:
    store = SqliteTicketStore()
    store.create_ticket(TicketCreate(summary="unrelated"))
    ids = [
        store.log_fault(DeviceFaultCreate(device_id="POS-1", description=f"f{i}")).id
        for i in range(2)
    ]
    assert ids == ["FLT-0001", "FLT-0002"]


def test_ticket_round_trip_keeps_every_field() -> None:
    store = SqliteTicketStore()
    created = store.create_ticket(
        TicketCreate(
            summary="Card reader offline",
            description="Reader shows no network",
            customer="Asha Stores",
            priority=Priority.HIGH,
            session_id="sess-1",
        )
    )
    assert created.status == "open"
    assert store.get_ticket(created.id) == created


def test_fault_round_trip_keeps_every_field() -> None:
    store = SqliteTicketStore()
    created = store.log_fault(
        DeviceFaultCreate(
            device_id="POS-42",
            fault_code="E17",
            description="Printer jam",
            location="Mysuru depot",
            session_id="sess-1",
        )
    )
    assert created.status == "logged"
    assert store.get_fault(created.id) == created


def test_defaults_are_applied() -> None:
    store = SqliteTicketStore()
    ticket = store.get_ticket(store.create_ticket(TicketCreate(summary="s")).id)
    assert ticket is not None
    assert (ticket.description, ticket.customer, ticket.priority) == ("", None, Priority.MEDIUM)


def test_created_at_is_utc_now() -> None:
    store = SqliteTicketStore()
    ticket = store.get_ticket(store.create_ticket(TicketCreate(summary="s")).id)
    assert ticket is not None
    assert ticket.created_at.utcoffset() == timedelta(0)
    assert abs(datetime.now(UTC) - ticket.created_at) < timedelta(seconds=5)


def test_get_missing_returns_none() -> None:
    store = SqliteTicketStore()
    store.create_ticket(TicketCreate(summary="s"))
    store.log_fault(DeviceFaultCreate(device_id="d", description="x"))
    assert store.get_ticket("TKT-9999") is None
    assert store.get_fault("FLT-9999") is None
    # A ticket id is not a fault id, and garbage is not an id at all.
    assert store.get_ticket("FLT-0001") is None
    assert store.get_fault("TKT-0001") is None
    for bad in ("", "1", "TKT-", "TKT-abc", "TKT-1; DROP TABLE tickets"):
        assert store.get_ticket(bad) is None


def test_lists_are_newest_first() -> None:
    store = SqliteTicketStore()
    assert store.list_tickets() == []
    assert store.list_faults() == []
    for i in range(3):
        store.create_ticket(TicketCreate(summary=f"t{i}"))
        store.log_fault(DeviceFaultCreate(device_id="d", description=f"f{i}"))
    assert [t.id for t in store.list_tickets()] == ["TKT-0003", "TKT-0002", "TKT-0001"]
    assert [f.id for f in store.list_faults()] == ["FLT-0003", "FLT-0002", "FLT-0001"]


def test_ids_continue_past_four_digits() -> None:
    store = SqliteTicketStore()
    store._conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('tickets', 9999)")
    created = store.create_ticket(TicketCreate(summary="s"))
    assert created.id == "TKT-10000"
    assert store.get_ticket("TKT-10000") == created


def test_persists_across_reopen(tmp_path: Path) -> None:
    db = tmp_path / "ticketing.db"
    first = SqliteTicketStore(db)
    ticket = first.create_ticket(TicketCreate(summary="keep me"))
    fault = first.log_fault(DeviceFaultCreate(device_id="d", description="keep me too"))
    first.close()

    second = SqliteTicketStore(db)
    assert second.get_ticket(ticket.id) == ticket
    assert second.get_fault(fault.id) == fault
    assert second.create_ticket(TicketCreate(summary="next")).id == "TKT-0002"
    second.close()


def test_concurrent_creates_get_unique_ids(tmp_path: Path) -> None:
    store = SqliteTicketStore(tmp_path / "ticketing.db")
    count = 200

    def create(i: int) -> str:
        if i % 2:
            return store.log_fault(DeviceFaultCreate(device_id="d", description=str(i))).id
        return store.create_ticket(TicketCreate(summary=str(i))).id

    with ThreadPoolExecutor(max_workers=16) as pool:
        ids = list(pool.map(create, range(count)))

    assert len(set(ids)) == count
    half = count // 2
    assert sorted(i for i in ids if i.startswith("TKT")) == [
        f"TKT-{n:04d}" for n in range(1, half + 1)
    ]
    assert len(store.list_tickets()) == half
    assert len(store.list_faults()) == half
    store.close()


def test_build_ticket_store_creates_data_dir(tmp_path: Path) -> None:
    data_dir = tmp_path / "nested" / "data"
    store = build_ticket_store(Settings(_env_file=None, data_dir=data_dir))
    store.create_ticket(TicketCreate(summary="s"))
    store.close()
    assert (data_dir / "ticketing.db").is_file()


def test_a_ticket_can_be_cancelled_and_noted_but_keeps_everything_else() -> None:
    store = SqliteTicketStore()
    created = store.create_ticket(
        TicketCreate(
            summary="s", asset_serial="P12-483901", fault_id="FLT-0001", chargeable_inr=2900
        )
    )

    store.update_ticket(created.id, note="visit not booked")
    updated = store.update_ticket(created.id, status="cancelled", note="plan failed")

    assert updated == store.get_ticket(created.id)
    assert (updated.status, updated.notes) == ("cancelled", ["visit not booked", "plan failed"])
    assert (updated.asset_serial, updated.fault_id, updated.chargeable_inr) == (
        "P12-483901",
        "FLT-0001",
        2900,
    )
    assert updated.summary == "s" and updated.created_at == created.created_at
    assert store.update_ticket("TKT-9999", note="x") is None
    assert store.update_ticket("nonsense", note="x") is None


def test_a_database_from_before_the_workflow_columns_is_upgraded_in_place(tmp_path) -> None:
    import sqlite3

    db = tmp_path / "ticketing.db"
    old = sqlite3.connect(db)
    old.executescript(
        """
        CREATE TABLE tickets (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, summary TEXT NOT NULL,
            description TEXT NOT NULL, customer TEXT, priority TEXT NOT NULL,
            session_id TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL
        );
        INSERT INTO tickets (summary, description, priority, status, created_at)
        VALUES ('old ticket', '', 'medium', 'open', '2026-12-01T10:00:00+00:00');
        """
    )
    old.commit()
    old.close()

    store = SqliteTicketStore(db)

    kept = store.get_ticket("TKT-0001")
    assert (kept.summary, kept.notes, kept.plan_id) == ("old ticket", [], None)
    assert store.update_ticket("TKT-0001", note="still works").notes == ["still works"]
    assert store.create_ticket(TicketCreate(summary="new", plan_id="PLN-0001")).id == "TKT-0002"
