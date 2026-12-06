"""An in-memory stand-in for the small part of the Firestore client the stores use."""

from __future__ import annotations

import threading
from typing import Any

from google.api_core.exceptions import AlreadyExists

_CREATE_LOCK = threading.Lock()


class FakeSnapshot:
    def __init__(self, doc_id: str, fields: dict[str, Any] | None) -> None:
        self.id = doc_id
        self.exists = fields is not None
        self._fields = fields

    def to_dict(self) -> dict[str, Any] | None:
        return dict(self._fields) if self._fields is not None else None


class FakeDocument:
    def __init__(self, docs: dict[str, dict[str, Any]], doc_id: str) -> None:
        self._docs = docs
        self._id = doc_id

    def create(self, fields: dict[str, Any]) -> None:
        with _CREATE_LOCK:  # like Firestore, create is atomic: exactly one writer wins an id
            if self._id in self._docs:
                raise AlreadyExists(f"{self._id} already exists")
            self._docs[self._id] = dict(fields)

    def set(self, fields: dict[str, Any]) -> None:
        self._docs[self._id] = dict(fields)

    def get(self) -> FakeSnapshot:
        return FakeSnapshot(self._id, self._docs.get(self._id))

    def delete(self) -> None:
        self._docs.pop(self._id, None)


class FakeQuery:
    def __init__(self, docs: dict[str, dict[str, Any]]) -> None:
        self._docs = docs
        self._order: tuple[str, bool] | None = None
        self._limit: int | None = None

    def order_by(self, field: str, direction: str = "ASCENDING") -> FakeQuery:
        self._order = (field, direction == "DESCENDING")
        return self

    def limit(self, count: int) -> FakeQuery:
        self._limit = count
        return self

    def stream(self) -> list[FakeSnapshot]:
        items = list(self._docs.items())
        if self._order:
            field, reverse = self._order
            items.sort(key=lambda item: item[1][field], reverse=reverse)
        return [FakeSnapshot(doc_id, fields) for doc_id, fields in items[: self._limit]]


class FakeCollection(FakeQuery):
    def document(self, doc_id: str) -> FakeDocument:
        return FakeDocument(self._docs, doc_id)

    def order_by(self, field: str, direction: str = "ASCENDING") -> FakeQuery:
        return FakeQuery(self._docs).order_by(field, direction)


class FakeFirestore:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, dict[str, Any]]] = {}

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self.data.setdefault(name, {}))
