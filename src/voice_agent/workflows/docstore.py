"""A very small document store, so every workflow record works on SQLite and Firestore.

The workflow engine keeps many kinds of record (plans, reservations, visits, the outbox,
the audit log, idempotency keys). Writing each of them twice, once per backend, would
double the code and the bugs. Instead everything is a JSON document in a named collection,
and the two backends implement the same five operations.

`create` is the one that matters: it fails if the id is taken, atomically, on both
backends. Idempotency keys, slot bookings and stock holds are all built on it, so two
writers (or two server instances) can never both win the same id.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Protocol

from voice_agent.config import Settings

Doc = dict[str, Any]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    collection TEXT NOT NULL,
    id         TEXT NOT NULL,
    body       TEXT NOT NULL,
    PRIMARY KEY (collection, id)
);
"""

# Firestore collections of the workflow engine share this prefix, so they are easy to tell
# apart from the ticketing and knowledge collections in the console.
FIRESTORE_PREFIX = "ops_"

_MAX_ATTEMPTS = 50


class DocStore(Protocol):
    """Documents are JSON objects: store dates as ISO strings, not datetime values."""

    def create(self, collection: str, doc_id: str, fields: Doc) -> bool:
        """Write a new document. Returns False, changing nothing, if the id is taken."""
        ...

    def get(self, collection: str, doc_id: str) -> Doc | None: ...

    def put(self, collection: str, doc_id: str, fields: Doc) -> None:
        """Write the whole document, replacing any earlier one."""
        ...

    def delete(self, collection: str, doc_id: str) -> None: ...

    def list(self, collection: str) -> list[tuple[str, Doc]]:
        """Every document in the collection, ordered by id."""
        ...


class SqliteDocStore:
    """`DocStore` on one SQLite table. A lock serialises statements across threads."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def create(self, collection: str, doc_id: str, fields: Doc) -> bool:
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    "INSERT INTO docs (collection, id, body) VALUES (?, ?, ?)",
                    (collection, doc_id, json.dumps(fields)),
                )
        except sqlite3.IntegrityError:
            return False
        return True

    def get(self, collection: str, doc_id: str) -> Doc | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT body FROM docs WHERE collection = ? AND id = ?", (collection, doc_id)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, collection: str, doc_id: str, fields: Doc) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO docs (collection, id, body) VALUES (?, ?, ?)",
                (collection, doc_id, json.dumps(fields)),
            )

    def delete(self, collection: str, doc_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM docs WHERE collection = ? AND id = ?", (collection, doc_id)
            )

    def list(self, collection: str) -> list[tuple[str, Doc]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, body FROM docs WHERE collection = ? ORDER BY id", (collection,)
            ).fetchall()
        return [(doc_id, json.loads(body)) for doc_id, body in rows]


class FirestoreDocStore:
    """`DocStore` on Firestore collections named `ops_<collection>`."""

    def __init__(self, client: Any) -> None:
        self._db = client

    def _document(self, collection: str, doc_id: str) -> Any:
        return self._db.collection(FIRESTORE_PREFIX + collection).document(doc_id)

    def create(self, collection: str, doc_id: str, fields: Doc) -> bool:
        from google.api_core.exceptions import Conflict

        try:
            self._document(collection, doc_id).create(dict(fields))
        except Conflict:
            return False
        return True

    def get(self, collection: str, doc_id: str) -> Doc | None:
        snapshot = self._document(collection, doc_id).get()
        return dict(snapshot.to_dict()) if snapshot.exists else None

    def put(self, collection: str, doc_id: str, fields: Doc) -> None:
        self._document(collection, doc_id).set(dict(fields))

    def delete(self, collection: str, doc_id: str) -> None:
        self._document(collection, doc_id).delete()

    def list(self, collection: str) -> list[tuple[str, Doc]]:
        snapshots = self._db.collection(FIRESTORE_PREFIX + collection).stream()
        return sorted((snapshot.id, dict(snapshot.to_dict())) for snapshot in snapshots)


def create_numbered(store: DocStore, collection: str, prefix: str, fields: Doc) -> str:
    """Store a new record under the next id, such as "VIS-0007", and return that id.

    The next number is one more than the highest stored. If another writer takes it first,
    `create` refuses and the number after is tried, so ids stay unique without a counter.
    Listing the collection to find the highest number is fine for mock volumes only.
    """
    numbers = [_number(prefix, doc_id) for doc_id, _ in store.list(collection)]
    number = max(numbers, default=0)
    for _ in range(_MAX_ATTEMPTS):
        number += 1
        doc_id = f"{prefix}-{number:04d}"
        if store.create(collection, doc_id, {**fields, "id": doc_id}):
            return doc_id
    raise RuntimeError(f"could not allocate an id in {collection}")


def _number(prefix: str, doc_id: str) -> int:
    head, _, digits = doc_id.partition("-")
    return int(digits) if head == prefix and digits.isdigit() else 0


def build_doc_store(settings: Settings) -> DocStore:
    """The document store for these settings: a SQLite file locally, Firestore when hosted."""
    if settings.storage_backend == "firestore":
        from voice_agent.firestore_client import make_firestore_client

        return FirestoreDocStore(make_firestore_client(settings))
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return SqliteDocStore(settings.data_dir / "workflows.db")
