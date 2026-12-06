"""SQLite-backed mock ticketing store."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from voice_agent.config import Settings
from voice_agent.contracts import (
    DeviceFault,
    DeviceFaultCreate,
    Ticket,
    TicketCreate,
    TicketStore,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    summary     TEXT NOT NULL,
    description TEXT NOT NULL,
    customer    TEXT,
    priority    TEXT NOT NULL,
    session_id  TEXT,
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS faults (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   TEXT NOT NULL,
    fault_code  TEXT,
    description TEXT NOT NULL,
    location    TEXT,
    session_id  TEXT,
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
"""

# Columns added after the first release. A database created before them gets each one
# with ALTER TABLE when the store opens, so existing tickets are kept.
_ADDED_TICKET_COLUMNS = {
    "asset_serial": "TEXT",
    "fault_id": "TEXT",
    "plan_id": "TEXT",
    "chargeable_inr": "INTEGER",
    "notes": "TEXT NOT NULL DEFAULT '[]'",
}

TICKET_PREFIX = "TKT"
FAULT_PREFIX = "FLT"


def format_id(prefix: str, seq: int) -> str:
    return f"{prefix}-{seq:04d}"


def parse_id(prefix: str, record_id: str) -> int | None:
    """Return the row number behind an id like 'TKT-0001', or None if malformed."""
    head, _, digits = record_id.partition("-")
    if head != prefix or not (digits.isascii() and digits.isdigit()):
        return None
    return int(digits)


def new_ticket(data: TicketCreate) -> Ticket:
    """A ticket stamped with the current time; the store fills in the id."""
    return Ticket(**data.model_dump(), id="", created_at=datetime.now(UTC))


def new_fault(data: DeviceFaultCreate) -> DeviceFault:
    return DeviceFault(**data.model_dump(), id="", created_at=datetime.now(UTC))


class SqliteTicketStore:
    """Implements `contracts.TicketStore` on one SQLite connection.

    A lock serialises every statement, so the store is safe to share between
    threads (FastAPI runs sync routes in a threadpool). Ids come from SQLite's
    AUTOINCREMENT sequence, so they stay unique and are never reused.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)
            present = {row["name"] for row in self._conn.execute("PRAGMA table_info(tickets)")}
            for column, kind in _ADDED_TICKET_COLUMNS.items():
                if column not in present:
                    self._conn.execute(f"ALTER TABLE tickets ADD COLUMN {column} {kind}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- tickets -----------------------------------------------------------

    def create_ticket(self, data: TicketCreate) -> Ticket:
        ticket = new_ticket(data)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT INTO tickets"
                " (summary, description, customer, priority, session_id, status, created_at,"
                " asset_serial, fault_id, plan_id, chargeable_inr, notes)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ticket.summary,
                    ticket.description,
                    ticket.customer,
                    ticket.priority.value,
                    ticket.session_id,
                    ticket.status,
                    ticket.created_at.isoformat(),
                    ticket.asset_serial,
                    ticket.fault_id,
                    ticket.plan_id,
                    ticket.chargeable_inr,
                    json.dumps(ticket.notes),
                ),
            )
        assert cursor.lastrowid is not None
        ticket.id = format_id(TICKET_PREFIX, cursor.lastrowid)
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        seq = parse_id(TICKET_PREFIX, ticket_id)
        if seq is None:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM tickets WHERE seq = ?", (seq,)).fetchone()
        return _ticket_from_row(row) if row else None

    def list_tickets(self) -> list[Ticket]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM tickets ORDER BY seq DESC").fetchall()
        return [_ticket_from_row(row) for row in rows]

    def update_ticket(
        self, ticket_id: str, *, status: str | None = None, note: str | None = None
    ) -> Ticket | None:
        seq = parse_id(TICKET_PREFIX, ticket_id)
        if seq is None:
            return None
        # One lock for the read and the write, so two notes added at once are both kept.
        with self._lock, self._conn:
            row = self._conn.execute("SELECT * FROM tickets WHERE seq = ?", (seq,)).fetchone()
            if row is None:
                return None
            ticket = _ticket_from_row(row)
            if status:
                ticket.status = status
            if note:
                ticket.notes.append(note)
            self._conn.execute(
                "UPDATE tickets SET status = ?, notes = ? WHERE seq = ?",
                (ticket.status, json.dumps(ticket.notes), seq),
            )
        return ticket

    # -- device faults -----------------------------------------------------

    def log_fault(self, data: DeviceFaultCreate) -> DeviceFault:
        fault = new_fault(data)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT INTO faults"
                " (device_id, fault_code, description, location, session_id, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    fault.device_id,
                    fault.fault_code,
                    fault.description,
                    fault.location,
                    fault.session_id,
                    fault.status,
                    fault.created_at.isoformat(),
                ),
            )
        assert cursor.lastrowid is not None
        fault.id = format_id(FAULT_PREFIX, cursor.lastrowid)
        return fault

    def get_fault(self, fault_id: str) -> DeviceFault | None:
        seq = parse_id(FAULT_PREFIX, fault_id)
        if seq is None:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM faults WHERE seq = ?", (seq,)).fetchone()
        return _fault_from_row(row) if row else None

    def list_faults(self) -> list[DeviceFault]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM faults ORDER BY seq DESC").fetchall()
        return [_fault_from_row(row) for row in rows]


def _ticket_from_row(row: sqlite3.Row) -> Ticket:
    fields = dict(row)
    fields["notes"] = json.loads(fields.get("notes") or "[]")
    return Ticket(id=format_id(TICKET_PREFIX, fields.pop("seq")), **fields)


def _fault_from_row(row: sqlite3.Row) -> DeviceFault:
    fields = dict(row)
    return DeviceFault(id=format_id(FAULT_PREFIX, fields.pop("seq")), **fields)


def build_ticket_store(settings: Settings) -> TicketStore:
    """The ticket store for these settings.

    "local" opens (creating if needed) the SQLite database under `settings.data_dir`;
    "firestore" uses Firestore, for hosting where the local disk does not persist.
    """
    if settings.storage_backend == "firestore":
        from voice_agent.firestore_client import make_firestore_client
        from voice_agent.ticketing.firestore_store import FirestoreTicketStore

        return FirestoreTicketStore(make_firestore_client(settings))
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return SqliteTicketStore(settings.data_dir / "ticketing.db")
