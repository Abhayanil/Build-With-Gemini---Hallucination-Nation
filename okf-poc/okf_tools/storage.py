"""Where the intake server keeps what must outlive one request.

Two small interfaces, each with a local and a Google Cloud implementation:

  Docs   small JSON records by collection and id   MemoryDocs, FileDocs | FirestoreDocs
  Blobs  file contents by key                       MemoryBlobs          | GcsBlobs

OKF_STORAGE chooses (see `from_env`):
  memory (default)  intakes in this process's memory, at most 50, lost on restart;
                    reported gaps in a local JSON-lines file (OKF_GAPS_FILE)
  cloud             intakes and gaps in Firestore, uploaded files in Cloud Storage, so any
                    instance of the service can finish what another started

The cloud classes import the Google libraries only when they are constructed, and take the
client as an argument so tests can pass a fake. They have not been run against Google Cloud.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from okf import Entry
from okf_tools.bookkeeper import Conflict
from okf_tools.intake import Intake

ROOT = Path(__file__).resolve().parents[1]


class Docs(Protocol):
    def get(self, collection: str, doc_id: str) -> dict | None: ...
    def set(self, collection: str, doc_id: str, doc: dict) -> None: ...
    def delete(self, collection: str, doc_id: str) -> None: ...
    def all(self, collection: str) -> list[dict]: ...


class Blobs(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


# ---- local implementations

class MemoryDocs:
    def __init__(self) -> None:
        self._data: dict[str, OrderedDict[str, dict]] = {}

    def get(self, collection, doc_id):
        doc = self._data.get(collection, {}).get(doc_id)
        return json.loads(json.dumps(doc)) if doc is not None else None  # a copy, as a database gives

    def set(self, collection, doc_id, doc):
        self._data.setdefault(collection, OrderedDict())[doc_id] = json.loads(json.dumps(doc))

    def delete(self, collection, doc_id):
        self._data.get(collection, {}).pop(doc_id, None)

    def all(self, collection):
        return [json.loads(json.dumps(d)) for d in self._data.get(collection, {}).values()]


class FileDocs:
    """One JSON-lines file; each line is {collection, id, doc}. Small volumes only: a write
    rewrites the file. Safe within one process, not across several."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def _read(self, collection: str) -> OrderedDict[str, dict]:
        f = self._path
        out: OrderedDict[str, dict] = OrderedDict()
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    if row.get("collection") == collection:
                        out[row["id"]] = row["doc"]
        return out

    def _write(self, collection: str, rows: OrderedDict[str, dict]) -> None:
        f = self._path
        keep = []
        if f.exists():  # other collections in the same file are left as they are
            keep = [ln for ln in f.read_text(encoding="utf-8").splitlines()
                    if ln.strip() and json.loads(ln).get("collection") != collection]
        mine = [json.dumps({"collection": collection, "id": i, "doc": d}, ensure_ascii=False)
                for i, d in rows.items()]
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f.suffix + ".tmp")
        tmp.write_text("".join(line + "\n" for line in keep + mine), encoding="utf-8")
        tmp.replace(f)

    def get(self, collection, doc_id):
        with self._lock:
            return self._read(collection).get(doc_id)

    def set(self, collection, doc_id, doc):
        with self._lock:
            rows = self._read(collection)
            rows[doc_id] = doc
            self._write(collection, rows)

    def delete(self, collection, doc_id):
        with self._lock:
            rows = self._read(collection)
            if rows.pop(doc_id, None) is not None:
                self._write(collection, rows)

    def all(self, collection):
        with self._lock:
            return list(self._read(collection).values())


class MemoryBlobs:
    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def put(self, key, data):
        self._data[key] = bytes(data)

    def get(self, key):
        return self._data[key]

    def delete(self, key):
        self._data.pop(key, None)


# ---- Google Cloud implementations

class FirestoreDocs:
    """Records as Firestore documents in `<prefix><collection>`.

    A record with a numeric `expires_at` also gets `expire_time`, a timestamp field that a
    Firestore TTL policy can act on.
    """

    def __init__(self, client: Any = None, prefix: str = "okf_") -> None:
        if client is None:
            from google.cloud import firestore  # lazy: local runs never load it
            client = firestore.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT") or None,
                                      database=os.getenv("OKF_FIRESTORE_DATABASE") or "(default)")
        self._client, self._prefix = client, prefix

    def _doc(self, collection, doc_id):
        return self._client.collection(self._prefix + collection).document(doc_id)

    def get(self, collection, doc_id):
        snap = self._doc(collection, doc_id).get()
        return self._plain(snap.to_dict()) if snap.exists else None

    def set(self, collection, doc_id, doc):
        if isinstance(doc.get("expires_at"), (int, float)):
            doc = {**doc, "expire_time": datetime.fromtimestamp(doc["expires_at"], timezone.utc)}
        self._doc(collection, doc_id).set(doc)

    @staticmethod
    def _plain(doc: dict) -> dict:
        return {k: v for k, v in doc.items() if k != "expire_time"}

    def delete(self, collection, doc_id):
        self._doc(collection, doc_id).delete()

    def all(self, collection):
        return [self._plain(snap.to_dict())
                for snap in self._client.collection(self._prefix + collection).stream()]


class GcsBlobs:
    """File contents as objects in one Cloud Storage bucket."""

    def __init__(self, bucket: Any = None) -> None:
        if bucket is None:
            from google.cloud import storage  # lazy: local runs never load it
            name = os.environ["OKF_GCS_BUCKET"]
            bucket = storage.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT") or None).bucket(name)
        self._bucket = bucket

    def put(self, key, data):
        self._bucket.blob(key).upload_from_string(data, content_type="application/octet-stream")

    def get(self, key):
        return self._bucket.blob(key).download_as_bytes()

    def delete(self, key):
        self._bucket.blob(key).delete()


# ---- intakes

_CLASSES = {"Intake": Intake, "Conflict": Conflict}


def _encode(value: Any, put_blob: Callable[[bytes], str]) -> Any:
    """An intake as JSON. Bytes go to the blob store and leave a reference behind."""
    if isinstance(value, Entry):
        return {"__entry__": value.model_dump(mode="json")}
    if isinstance(value, (bytes, bytearray)):
        return {"__blob__": put_blob(bytes(value))}
    if is_dataclass(value) and not isinstance(value, type):
        return {"__class__": type(value).__name__,
                "fields": {f.name: _encode(getattr(value, f.name), put_blob) for f in fields(value)}}
    if isinstance(value, tuple):
        return {"__tuple__": [_encode(v, put_blob) for v in value]}
    if isinstance(value, list):
        return [_encode(v, put_blob) for v in value]
    if isinstance(value, dict):
        return {"__dict__": [{"k": k, "v": _encode(v, put_blob)} for k, v in value.items()]}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"cannot store {type(value).__name__}")


def _decode(value: Any, get_blob: Callable[[str], bytes]) -> Any:
    if isinstance(value, list):
        return [_decode(v, get_blob) for v in value]
    if not isinstance(value, dict):
        return value
    if "__entry__" in value:
        return Entry.model_validate(value["__entry__"])
    if "__blob__" in value:
        return get_blob(value["__blob__"])
    if "__tuple__" in value:
        return tuple(_decode(v, get_blob) for v in value["__tuple__"])
    if "__dict__" in value:
        return {pair["k"]: _decode(pair["v"], get_blob) for pair in value["__dict__"]}
    cls = _CLASSES[value["__class__"]]
    return cls(**{k: _decode(v, get_blob) for k, v in value["fields"].items()})


class IntakeStore:
    """Checked uploads waiting for their pull request, with who submitted each.

    `keep` caps how many are held (oldest dropped first); `ttl_seconds` makes an intake
    unusable after that long. Set a Firestore TTL policy on `expires_at` and a bucket
    lifecycle rule as well (docs/DEPLOY.md): this class only deletes what it is asked about.
    """
    COLLECTION = "intakes"

    def __init__(self, docs: Docs, blobs: Blobs, keep: int | None = None,
                 ttl_seconds: float | None = None, now: Callable[[], float] = time.time) -> None:
        self._docs, self._blobs, self._keep, self._ttl, self._now = docs, blobs, keep, ttl_seconds, now

    def put(self, intake_id: str, intake: Intake, requester: str) -> None:
        keys: list[str] = []

        def put_blob(data: bytes) -> str:
            keys.append(f"intakes/{intake_id}/{len(keys) + 1:04d}")
            self._blobs.put(keys[-1], data)
            return keys[-1]

        now = self._now()
        # The intake is one JSON string: no limits on field names or nesting apply to it.
        # A Firestore document holds 1 MiB; file contents are in the blob store, not here.
        self._docs.set(self.COLLECTION, intake_id, {
            "id": intake_id, "requester": requester, "created_at": now,
            "expires_at": now + self._ttl if self._ttl else None,
            "intake": json.dumps(_encode(intake, put_blob), ensure_ascii=False), "blobs": keys})
        if self._keep:
            rows = sorted(self._docs.all(self.COLLECTION), key=lambda d: d["created_at"])
            for old in rows[:-self._keep]:
                self.delete(old["id"])

    def get(self, intake_id: str) -> tuple[Intake, str] | None:
        doc = self._docs.get(self.COLLECTION, intake_id)
        if doc is None:
            return None
        if doc.get("expires_at") and doc["expires_at"] < self._now():
            self.delete(intake_id)
            return None
        return _decode(json.loads(doc["intake"]), self._blobs.get), doc["requester"]

    def delete(self, intake_id: str) -> None:
        doc = self._docs.get(self.COLLECTION, intake_id)
        if doc is None:
            return
        for key in doc.get("blobs", []):
            self._blobs.delete(key)
        self._docs.delete(self.COLLECTION, intake_id)


@dataclass
class Storage:
    intakes: IntakeStore
    gaps: Docs
    backend: str


def from_env(firestore_client: Any = None, bucket: Any = None) -> Storage:
    backend = (os.getenv("OKF_STORAGE") or "memory").strip().lower()
    if backend == "memory":
        gaps = FileDocs(os.getenv("OKF_GAPS_FILE") or ROOT / "gaps.jsonl")
        return Storage(IntakeStore(MemoryDocs(), MemoryBlobs(), keep=50), gaps, backend)
    if backend == "cloud":
        if bucket is None and not os.getenv("OKF_GCS_BUCKET"):
            raise RuntimeError("OKF_STORAGE=cloud needs OKF_GCS_BUCKET")
        docs = FirestoreDocs(firestore_client)
        ttl = float(os.getenv("OKF_INTAKE_TTL_HOURS") or 24) * 3600
        return Storage(IntakeStore(docs, GcsBlobs(bucket), ttl_seconds=ttl), docs, backend)
    raise RuntimeError(f"OKF_STORAGE must be memory or cloud, not {backend!r}")
