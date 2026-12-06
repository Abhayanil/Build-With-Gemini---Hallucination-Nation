from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from fakes import FakeLLM, gold_for  # noqa: E402
from okf_tools import github_pr, server  # noqa: E402

INBOX = Path(__file__).resolve().parents[1] / "inbox" / "dev"
DOC = INBOX / "d05-price-list-2027-q1.md"


@pytest.fixture
def client(tmp_path, monkeypatch):
    from build_reference_kb import reference_entries
    from okf import dump_entry
    for e in reference_entries():  # the approved 2026 Q4 prices, open-ended until Q1 2027 arrives
        if e.id.endswith("-2026-q4"):
            (tmp_path / f"{e.id}.md").write_text(dump_entry(e.model_copy(update={"effective_to": None})))
    monkeypatch.setenv("OKF_KB_DIR", str(tmp_path))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    server.app.state.llm = FakeLLM(gold_for(DOC.name))
    yield TestClient(server.app)
    server.app.state.llm = None


def test_upload_then_open_pr(client, monkeypatch):
    assert client.get("/").status_code == 200
    r = client.post("/api/intake", files={"file": (DOC.name, DOC.read_bytes())}, data={"requester": "Ravi"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert len(d["drafts"]) == 3 and len(d["updates"]) == 3 and d["can_submit"] and "submitted by Ravi" in d["pr_body"]
    seen = {}
    monkeypatch.setattr(github_pr, "open_pr", lambda it, body: seen.setdefault("n", len(it.files)) and "https://pr/1")
    r = client.post(f"/api/intake/{d['id']}/pr")
    assert r.json() == {"url": "https://pr/1"} and seen["n"] == 4  # source doc + 3 drafts (Q4 prices are end-dated on approval)
    assert client.post(f"/api/intake/{d['id']}/pr").status_code == 404  # one PR per submission


def test_flagged_facts_are_returned_per_draft(client):
    entries = gold_for(DOC.name)
    entries[0]["facts"][0]["provenance"] = "inferred"  # a price that is not in the document is dropped instead
    server.app.state.llm = FakeLLM(entries)
    d = client.post("/api/intake", files={"file": (DOC.name, DOC.read_bytes())}).json()
    assert [x["flagged"] for x in d["drafts"]] == [["list_price_inr"], [], []]


def test_rejects_unsupported_file_type(client):
    assert client.post("/api/intake", files={"file": ("x.exe", b"MZ")}).status_code == 415


def test_open_pr_calls_github(monkeypatch):
    from okf_tools.intake import run_intake
    calls = []

    def fake_call(method, path, body=None):
        calls.append((method, path))
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": "base"}}
        if "/git/commits/" in path:
            return {"tree": {"sha": "t0"}}
        if path.endswith("/pulls"):
            return {"number": 7, "html_url": "https://github.com/o/r/pull/7"}
        return {"sha": "s"}

    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.setattr(github_pr, "_call", fake_call)
    d08 = INBOX / "d08-troubleshooting-ecg-3.md"
    it = run_intake(d08.read_bytes(), d08.name, "/nonexistent", FakeLLM(gold_for(d08.name)))
    assert github_pr.open_pr(it, "body") == "https://github.com/o/r/pull/7"
    assert sum(1 for m, p in calls if p.endswith("/git/blobs")) == 4
    assert ("POST", "/repos/o/r/issues/7/labels") in calls


def test_gemini_outage_returns_502_with_plain_message(client, monkeypatch):
    import okf_tools.structurer as st

    def down(*a):
        raise TimeoutError()

    monkeypatch.setattr(st, "_sleep", lambda s: None)
    server.app.state.llm = down
    r = client.post("/api/intake", files={"file": (DOC.name, DOC.read_bytes())})
    assert r.status_code == 502 and "try again" in r.json()["detail"].lower()


def test_dotenv_strips_quotes(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text('OKF_T1="quoted"\nOKF_T2=\'single\'\nOKF_T3=plain\n# OKF_T4=x\n')
    for k in ("OKF_T1", "OKF_T2", "OKF_T3", "OKF_T4"):
        monkeypatch.delenv(k, raising=False)
    server._load_dotenv(tmp_path / ".env")
    import os
    assert (os.environ["OKF_T1"], os.environ["OKF_T2"], os.environ["OKF_T3"]) == ("quoted", "single", "plain")
    assert "OKF_T4" not in os.environ


def test_without_gemini_entries_file_works_and_raw_doc_explains(tmp_path, monkeypatch):
    from okf_tools import llm
    monkeypatch.setenv("OKF_KB_DIR", str(tmp_path))
    monkeypatch.setattr(llm, "configured", lambda: False)
    server.app.state.llm = None
    c = TestClient(server.app)
    entry = (b"---\nid: warranty-cardiora-pulse-3-v1\ntype: warranty\ntitle: Pulse-3 warranty v1\n"
             b"entity: cardiora-pulse-3\neffective_from: 2026-01-01\nowner: Support\n"
             b"facts:\n  - {key: warranty_months, value: 12}\n---\n")
    r = c.post("/api/intake", files={"file": ("w.md", entry)})
    assert r.status_code == 200 and r.json()["mode"] == "entries" and len(r.json()["drafts"]) == 1
    r = c.post("/api/intake", files={"file": (DOC.name, DOC.read_bytes())})
    assert r.status_code == 503 and "ready-made OKF entries" in r.json()["detail"]


def test_invalid_entries_file_returns_400_with_the_errors(client):
    bad = b"---\nid: Bad Id\ntype: warranty\ntitle: Warranty\nentity: e\neffective_from: 2026-01-01\nowner: o\n---\n"
    r = client.post("/api/intake", files={"file": ("w.md", bad)})
    assert r.status_code == 400 and "entry Bad Id: id: String should match pattern" in r.json()["detail"]
