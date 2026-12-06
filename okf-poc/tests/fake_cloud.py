"""In-memory stand-ins for the small parts of the Firestore and Cloud Storage clients that
okf_tools.storage uses. They refuse what the real services refuse where that is easy to
get wrong: values Firestore cannot store, documents over 1 MiB, missing objects."""
from __future__ import annotations

import json
from datetime import datetime


def _check(value, in_array=False):
    if isinstance(value, dict):
        for k, v in value.items():
            assert isinstance(k, str) and k, f"Firestore field names are non-empty strings: {k!r}"
            _check(v)
    elif isinstance(value, list):
        assert not in_array, "Firestore does not store an array directly inside an array"
        for v in value:
            _check(v, in_array=True)
    else:
        assert value is None or isinstance(value, (str, int, float, bool, bytes, datetime)), type(value)


class FakeSnapshot:
    def __init__(self, doc_id, fields):
        self.id, self.exists, self._fields = doc_id, fields is not None, fields

    def to_dict(self):
        return dict(self._fields) if self._fields is not None else None


class FakeDocument:
    def __init__(self, docs, doc_id):
        self._docs, self._id = docs, doc_id

    def set(self, fields):
        _check(fields)
        size = len(json.dumps(fields, default=str).encode())
        assert size < 1024 * 1024, f"Firestore documents hold at most 1 MiB, this one is {size} bytes"
        self._docs[self._id] = dict(fields)

    def get(self):
        return FakeSnapshot(self._id, self._docs.get(self._id))

    def delete(self):
        self._docs.pop(self._id, None)


class FakeCollection:
    def __init__(self, docs):
        self._docs = docs

    def document(self, doc_id):
        return FakeDocument(self._docs, doc_id)

    def stream(self):
        return [FakeSnapshot(i, f) for i, f in self._docs.items()]


class FakeFirestore:
    def __init__(self):
        self.data: dict[str, dict[str, dict]] = {}

    def collection(self, name):
        return FakeCollection(self.data.setdefault(name, {}))


class FakeBlob:
    def __init__(self, objects, key):
        self._objects, self._key = objects, key

    def upload_from_string(self, data, content_type=None):
        assert isinstance(data, bytes)
        self._objects[self._key] = data

    def download_as_bytes(self):
        if self._key not in self._objects:
            raise KeyError(f"404 no such object: {self._key}")
        return self._objects[self._key]

    def delete(self):
        if self._key not in self._objects:
            raise KeyError(f"404 no such object: {self._key}")
        del self._objects[self._key]


class FakeBucket:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def blob(self, key):
        return FakeBlob(self.objects, key)
