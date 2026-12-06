"""Bulk upload: several documents in one go, checked in order, one pull request."""
from pathlib import Path

import pytest

from fakes import FakeLLM, gold_for
from okf_tools import bulk

INBOX = Path(__file__).resolve().parents[1] / "inbox" / "dev"
Q4, Q1, TS = (INBOX / n for n in ("d04-price-list-2026-q4.md", "d05-price-list-2027-q1.md",
                                  "d08-troubleshooting-ecg-3.md"))
SPECS = [INBOX / n for n in ("d01-vireo-ecg-3-product-sheet.md", "d02-vireo-ecg-12-product-sheet.md",
                             "d03-vireo-link-gateway-spec.md")]


def docs(*paths):
    return [(p.name, p.read_bytes()) for p in paths]


def llm(*paths):
    return FakeLLM(*[gold_for(p.name) for p in paths])


def test_a_later_document_is_checked_against_the_earlier_ones(tmp_path):
    """The Q1 price list replaces the Q4 one uploaded with it. Alone, against an empty
    knowledge base, its `supersedes` links would point at nothing."""
    order = [*SPECS, Q4, Q1]
    it = bulk.run_bulk(docs(*order), tmp_path, llm(*order))

    assert it.problems == [] and not it.blocked
    assert len(it.drafts) == 3 + 3 + 3 and len({d.id for d in it.drafts}) == 9
    assert it.doc == ("inbox/submitted/5 documents: d01-vireo-ecg-3-product-sheet.md, "
                      "d02-vireo-ecg-12-product-sheet.md, d03-vireo-link-gateway-spec.md, "
                      "d04-price-list-2026-q4.md, d05-price-list-2027-q1.md")
    # Every source document and every entry is in the one change, each exactly once.
    assert sorted(it.files) == sorted([f"inbox/submitted/{p.name}" for p in order]
                                      + [f"kb/{d.type.value}/{d.id}.md" for d in it.drafts])
    # Whatever the bookkeeper did to a Q4 draft because of Q1 is in the draft and its file,
    # not listed as a change to an existing entry: nothing existed before this batch.
    assert it.updates == []
    from okf import dump_entry
    for d in it.drafts:
        assert it.files[f"kb/{d.type.value}/{d.id}.md"] == dump_entry(d).encode()

    alone = bulk.run_bulk(docs(Q1), tmp_path, llm(Q1))
    assert any("but there is no entry with that id" in p for p in alone.problems)


def test_the_wrong_order_is_reported_not_guessed(tmp_path):
    order = [*SPECS, Q1, Q4]
    it = bulk.run_bulk(docs(*order), tmp_path, llm(*order))
    assert it.blocked and any("replaces price-vireo-ecg-3-2026-q4, but there is no entry with that id" in p for p in it.problems)


def test_warnings_name_their_document_and_one_document_is_plain_intake(tmp_path):
    bad = gold_for(TS.name)
    bad[0]["facts"][1]["value"] = "the moon is out of alignment"  # not in the document
    order = [*SPECS, TS]
    it = bulk.run_bulk(docs(*order), tmp_path, FakeLLM(*[gold_for(p.name) for p in SPECS], bad))
    assert it.warnings and all(w.startswith(TS.name + ": ") for w in it.warnings)
    assert it.flagged == {bad[0]["id"]: ["meaning"]}

    one = bulk.run_bulk(docs(TS), tmp_path, llm(TS))
    assert one.doc == f"inbox/submitted/{TS.name}" and len(one.drafts) == 3


def test_a_bad_batch_is_refused_and_a_failing_document_is_named(tmp_path):
    with pytest.raises(bulk.BulkError, match="same file name"):
        bulk.run_bulk([("a/x.md", b"1"), ("b/x.md", b"2")], tmp_path, None)
    with pytest.raises(bulk.BulkError, match="at most 10"):
        bulk.run_bulk([(f"{i}.md", b"x") for i in range(11)], tmp_path, None)
    with pytest.raises(bulk.BulkError):
        bulk.run_bulk([], tmp_path, None)
    with pytest.raises(bulk.DocumentError) as e:  # the second document needs Gemini and there is none
        entries = b"---\nid: warranty-x-v1\ntype: warranty\ntitle: X warranty\nentity: x\n" \
                  b"effective_from: 2026-01-01\nowner: Support\nfacts:\n  - {key: warranty_months, value: 12}\n---\n"
        bulk.run_bulk([("w.md", entries), (TS.name, TS.read_bytes())], tmp_path, None)
    assert e.value.filename == TS.name
    assert list(tmp_path.iterdir()) == []  # the knowledge base on disk is never written to


# ---- the server

@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okf_tools import api, identity, server
    monkeypatch.setenv("OKF_KB_DIR", str(tmp_path))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    for name in ("OKF_STORAGE", "OKF_AUTH"):
        monkeypatch.delenv(name, raising=False)
    api.reset_store()
    identity.reset()
    yield TestClient(server.app)
    server.app.state.llm = None
    api.reset_store()


def upload(client, *paths, **data):
    return client.post("/api/intake/bulk", files=[("files", (p.name, p.read_bytes())) for p in paths], data=data)


def test_bulk_upload_then_one_pull_request(client, monkeypatch):
    from okf_tools import github_pr, server
    order = [*SPECS, Q4, Q1]
    server.app.state.llm = llm(*order)
    r = upload(client, *order, requester="Ravi")
    assert r.status_code == 200, r.text
    d = r.json()
    assert len(d["drafts"]) == 9 and d["problems"] == [] and d["can_submit"] and len(d["files"]) == 14
    assert "5 documents" in d["pr_body"] and "submitted by Ravi" in d["pr_body"]

    seen = {}
    monkeypatch.setattr(github_pr, "open_pr", lambda it, body: seen.update(n=len(it.files), doc=it.doc) or "https://pr/1")
    assert client.post(f"/api/intake/{d['id']}/pr").json() == {"url": "https://pr/1"}
    assert seen["n"] == 14 and seen["doc"].startswith("inbox/submitted/5 documents: ")


def test_bulk_errors_name_the_document(client):
    from okf_tools import server
    server.app.state.llm = None
    assert upload(client, SPECS[0], SPECS[0]).status_code == 400
    r = client.post("/api/intake/bulk", files=[("files", ("a.md", b"x")), ("files", ("b.exe", b"MZ"))])
    assert r.status_code == 415

    def down(*a):
        raise TimeoutError()

    import okf_tools.structurer as st
    server.app.state.llm = down
    orig, st._sleep = st._sleep, lambda s: None
    try:
        r = upload(client, SPECS[0], TS)
    finally:
        st._sleep = orig
    assert r.status_code == 502 and r.json()["detail"].startswith(SPECS[0].name + ": Gemini is busy")
