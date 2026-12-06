"""Intakes survive in whichever store is configured; the cloud store is tested against fakes."""
from pathlib import Path

import pytest

from fake_cloud import FakeBucket, FakeFirestore
from fakes import FakeLLM, gold_for
from okf_tools import storage
from okf_tools.intake import run_intake

INBOX = Path(__file__).resolve().parents[1] / "inbox" / "dev"
DOC = INBOX / "d05-price-list-2027-q1.md"
D08 = INBOX / "d08-troubleshooting-ecg-3.md"  # needs nothing in the knowledge base


@pytest.fixture
def intake(tmp_path):
    from build_reference_kb import reference_entries
    from okf import dump_entry
    for e in reference_entries():  # so the intake has updates as well as drafts
        if e.id.endswith("-2026-q4"):
            (tmp_path / f"{e.id}.md").write_text(dump_entry(e.model_copy(update={"effective_to": None})))
    return run_intake(DOC.read_bytes(), DOC.name, tmp_path, FakeLLM(gold_for(DOC.name)))


def cloud(now=lambda: 1000.0, ttl=3600.0):
    db, bucket = FakeFirestore(), FakeBucket()
    store = storage.IntakeStore(storage.FirestoreDocs(db), storage.GcsBlobs(bucket), ttl_seconds=ttl, now=now)
    return store, db, bucket


def test_an_intake_comes_back_from_firestore_and_gcs_exactly_as_it_went_in(intake):
    store, db, bucket = cloud()
    store.put("abc", intake, "ravi@example.com")

    back, requester = store.get("abc")
    assert back == intake and requester == "ravi@example.com"  # entries, tuples, conflicts, bytes
    # File contents are objects in the bucket; the Firestore document only refers to them.
    assert sorted(bucket.objects.values()) == sorted(intake.files.values())
    doc = db.data["okf_intakes"]["abc"]
    assert doc["blobs"] == sorted(bucket.objects) and DOC.read_text()[:40] not in doc["intake"]
    assert doc["expire_time"].timestamp() == 4600.0  # the field a Firestore TTL policy acts on

    store.delete("abc")
    assert store.get("abc") is None and bucket.objects == {} and db.data["okf_intakes"] == {}


def test_a_conflict_report_survives_storage(tmp_path):
    from okf_tools.bookkeeper import Conflict
    from okf_tools.intake import Intake
    it = Intake("inbox/submitted/x.md", [], [], [Conflict(("a", "b"), "warranty_months", (12, 24))],
                ["p"], ["w"], {"a": ["k"]}, "entries", {"inbox/submitted/x.md": b"\x00\xff"})
    store, _, _ = cloud()
    store.put("i", it, "")
    assert store.get("i") == (it, "")


def test_an_expired_intake_is_gone_and_its_files_are_deleted(intake):
    clock = [1000.0]
    store, db, bucket = cloud(now=lambda: clock[0], ttl=60.0)
    store.put("abc", intake, "ravi")
    clock[0] = 1059.0
    assert store.get("abc") is not None
    clock[0] = 1061.0
    assert store.get("abc") is None
    assert bucket.objects == {} and db.data["okf_intakes"] == {}


def test_memory_store_keeps_the_newest_fifty(intake):
    clock = [0.0]

    def tick():
        clock[0] += 1
        return clock[0]

    blobs = storage.MemoryBlobs()
    store = storage.IntakeStore(storage.MemoryDocs(), blobs, keep=50, now=tick)
    for i in range(52):
        store.put(f"i{i}", intake, "")
    assert store.get("i0") is None and store.get("i1") is None
    assert store.get("i2") is not None and store.get("i51") == (intake, "")
    assert len(blobs._data) == 50 * len(intake.files)  # the dropped intakes' files went too


def test_file_docs_persist_and_keep_collections_apart(tmp_path):
    path = tmp_path / "data" / "gaps.jsonl"
    docs = storage.FileDocs(path)
    docs.set("gaps", "g1", {"question": "कीमत?", "count": 1})
    docs.set("other", "g1", {"x": 1})
    docs.set("gaps", "g1", {"question": "कीमत?", "count": 2})

    again = storage.FileDocs(path)  # a restart
    assert again.get("gaps", "g1") == {"question": "कीमत?", "count": 2}
    assert again.all("other") == [{"x": 1}] and again.get("gaps", "nope") is None
    again.delete("gaps", "g1")
    assert storage.FileDocs(path).all("gaps") == [] and len(path.read_text().splitlines()) == 1


def test_settings_choose_the_store(tmp_path, monkeypatch):
    monkeypatch.delenv("OKF_STORAGE", raising=False)
    monkeypatch.setenv("OKF_GAPS_FILE", str(tmp_path / "gaps.jsonl"))
    local = storage.from_env()
    assert local.backend == "memory" and isinstance(local.gaps, storage.FileDocs)

    monkeypatch.setenv("OKF_STORAGE", "cloud")
    monkeypatch.delenv("OKF_GCS_BUCKET", raising=False)
    with pytest.raises(RuntimeError, match="OKF_GCS_BUCKET"):
        storage.from_env(firestore_client=FakeFirestore())  # never a silent fallback to memory
    hosted = storage.from_env(firestore_client=FakeFirestore(), bucket=FakeBucket())
    assert hosted.backend == "cloud" and isinstance(hosted.gaps, storage.FirestoreDocs)

    monkeypatch.setenv("OKF_STORAGE", "sqlite")
    with pytest.raises(RuntimeError, match="memory or cloud"):
        storage.from_env()


def test_the_server_uses_the_cloud_store_when_configured(tmp_path, monkeypatch):
    """Upload on one instance, open the pull request on another: nothing is held in memory."""
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okf_tools import api, github_pr, server
    db, bucket = FakeFirestore(), FakeBucket()
    monkeypatch.setenv("OKF_KB_DIR", str(tmp_path))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.setenv("OKF_STORAGE", "cloud")
    monkeypatch.setattr(api, "_storage", storage.from_env(firestore_client=db, bucket=bucket))
    server.app.state.llm = FakeLLM(gold_for(D08.name))
    try:
        c = TestClient(server.app)
        assert c.get("/api/health").json()["storage"] == "cloud"
        d = c.post("/api/intake", files={"file": (D08.name, D08.read_bytes())}, data={"requester": "Ravi"}).json()
        assert list(db.data["okf_intakes"]) == [d["id"]] and len(bucket.objects) == 4  # document + 3 drafts

        # A different instance: fresh objects over the same Firestore and bucket.
        monkeypatch.setattr(api, "_storage", storage.from_env(firestore_client=db, bucket=bucket))
        seen = {}
        monkeypatch.setattr(github_pr, "open_pr", lambda it, body: seen.update(files=it.files, body=body) or "https://pr/1")
        assert c.post(f"/api/intake/{d['id']}/pr").json() == {"url": "https://pr/1"}
        assert seen["files"]["inbox/submitted/" + D08.name] == D08.read_bytes() and "submitted by Ravi" in seen["body"]
        assert db.data["okf_intakes"] == {} and bucket.objects == {}  # cleaned up once the PR is open
    finally:
        server.app.state.llm = None
