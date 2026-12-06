"""okf_tools.search and the HTTP API over it (openapi/search-api.yaml)."""
import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from build_reference_kb import main as build_kb
from okf_tools import search as S

ROOT = Path(__file__).resolve().parents[1]
SPEC = yaml.safe_load((ROOT / "openapi" / "search-api.yaml").read_text(encoding="utf-8"))
DEC, JAN = date(2026, 12, 5), date(2027, 1, 15)


@pytest.fixture(scope="module")
def kb(tmp_path_factory):
    d = tmp_path_factory.mktemp("kb")
    build_kb(str(d))
    return d


def top(kb, q, day=DEC):
    hits = S.search(q, "en", day, kb)
    return (hits[0]["entry_id"], hits[0]["score"]) if hits else (None, 0.0)


def test_words_from_other_languages_and_scripts_become_english_ones():
    assert S.tokens("वायरियो ईसीजी-3 की कीमत कितनी है?") == ["ecg", "3", "price"]
    assert S.tokens("ECG-12 ಬೆಲೆ ಎಷ್ಟು") == ["ecg", "12", "price"]
    assert S.tokens("ECG-3 விலை என்ன") == ["ecg", "3", "price"]
    assert S.tokens("ECG-१२ ki warranty kitne mahine") == ["ecg", "12", "ki", "warranty", "kitne", "months"]
    assert S.tokens("Wi-Fi not working") == ["wifi", "broken"]
    assert S.tokens("टीवी") == ["tv"] and S.tokens("की") == []  # a spelling needs two letters


def test_the_date_decides_which_price_is_returned(kb):
    assert top(kb, "What is the price of the ECG-3?")[0] == "price-vireo-ecg-3-2026-q4"
    assert top(kb, "What is the price of the ECG-3?", JAN)[0] == "price-vireo-ecg-3-2027-q1"
    assert top(kb, "ECG-3 का दाम?", JAN)[0] == "price-vireo-ecg-3-2027-q1"


def test_it_does_not_answer_from_a_neighbouring_product_or_kind(kb):
    assert S.search("What is the price of the Vireo ECG-24?", "en", DEC, kb) == []  # no such model
    assert S.search("What does error E99 mean on the ECG-3?", "en", DEC, kb) == []  # no such code
    assert S.search("What is the warranty on the Vireo Link?", "en", DEC, kb) == []  # none written
    assert S.search("Is there a discount scheme?", "en", JAN, kb) == []  # ended in December
    assert top(kb, "Is there a discount scheme?")[0] == "scheme-clinic-starter-2026"


def test_a_question_nothing_supports_scores_below_the_abstain_line(kb):
    assert S.search("Who won the cricket match yesterday?", "en", DEC, kb) == []
    # The product is known but nothing about its colour is: not an answer.
    assert top(kb, "What colour is the ECG-3?")[1] < 0.35
    assert top(kb, "What is the battery life of the ECG-3?") == ("spec-vireo-ecg-3", pytest.approx(0.5))


def test_a_fault_code_picks_the_entry_for_that_code(kb):
    assert top(kb, "ECG-3 is showing E47")[0] == "ts-vireo-ecg-3-e47"
    assert top(kb, "E21 का क्या मतलब है?")[0] == "ts-vireo-ecg-3-e21"
    hit = S.search("ECG-3 E47 keeps coming back", "en", DEC, kb)[0]
    assert hit["facts"]["escalate_to_service"] is True and hit["status"] == "approved"


def test_edits_to_the_knowledge_base_are_seen_without_a_restart(tmp_path):
    build_kb(str(tmp_path))
    assert top(tmp_path, "price of the ECG-3")[0] == "price-vireo-ecg-3-2026-q4"
    (tmp_path / "pricing_scheme" / "price-vireo-ecg-3-2026-q4.md").unlink()
    assert S.search("price of the ECG-3", "en", DEC, tmp_path) == []


# ---- HTTP

def _matches(value, schema, path="$"):
    """Check a response against the part of JSON Schema the spec uses."""
    if "$ref" in schema:
        schema = SPEC["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    for part in schema.get("allOf", []):
        _matches(value, part, path)
    if "oneOf" in schema:
        assert sum(_ok(value, s) for s in schema["oneOf"]) >= 1, f"{path}: {value!r}"
    if value is None:
        assert schema.get("nullable"), f"{path} is null"
        return
    kind = schema.get("type")
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
    if kind:
        assert isinstance(value, types[kind]) and not (kind in ("integer", "number") and isinstance(value, bool)), \
            f"{path}: {value!r} is not {kind}"
    if "enum" in schema:
        assert value in schema["enum"], f"{path}: {value!r}"
    if schema.get("format") == "date":
        date.fromisoformat(value)
    if "minimum" in schema:
        assert schema["minimum"] <= value <= schema.get("maximum", value), f"{path}: {value!r}"
    if kind == "object":
        for key in schema.get("required", []):
            assert key in value, f"{path}.{key} is missing"
        for key, sub in schema.get("properties", {}).items():
            if key in value:
                _matches(value[key], sub, f"{path}.{key}")
        if isinstance(schema.get("additionalProperties"), dict):
            for key, v in value.items():
                _matches(v, schema["additionalProperties"], f"{path}.{key}")
    if kind == "array":
        for i, v in enumerate(value):
            _matches(v, schema["items"], f"{path}[{i}]")


def _ok(value, schema):
    try:
        _matches(value, schema)
        return True
    except AssertionError:
        return False


def _schema(path, method, status):
    return SPEC["paths"][path][method]["responses"][status]["content"]["application/json"]["schema"]


@pytest.fixture
def client(kb, tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okf_tools import api, identity, server
    monkeypatch.setenv("OKF_KB_DIR", str(kb))
    monkeypatch.setenv("OKF_GAPS_FILE", str(tmp_path / "gaps.jsonl"))
    for name in ("OKF_STORAGE", "OKF_AUTH", "OKF_GAPS_ISSUES"):
        monkeypatch.delenv(name, raising=False)
    api.reset_store()
    identity.reset()
    yield TestClient(server.app)
    api.reset_store()


def test_search_and_entry_responses_match_the_openapi_contract(client):
    r = client.get("/search", params={"q": "ECG-3 ki price kitni hai?", "lang": "hi-latn", "as_of": "2026-12-05"})
    assert r.status_code == 200
    _matches(r.json(), _schema("/search", "get", "200"))
    hit = r.json()["hits"][0]
    assert r.json()["as_of"] == "2026-12-05" and hit["entry_id"] == "price-vireo-ecg-3-2026-q4"
    assert hit["facts"]["list_price_inr"] == 38000 and hit["effective_to"] == "2026-12-31"

    r = client.get("/entry/price-vireo-ecg-3-2026-q4", params={"as_of": "2026-12-05"})
    assert r.status_code == 200
    _matches(r.json(), _schema("/entry/{id}", "get", "200"))
    assert r.json()["type"] == "pricing_scheme" and "list_price_inr" in r.json()["body"]

    _matches(client.get("/health").json(), _schema("/health", "get", "200"))
    assert client.get("/health").json() == {"status": "ok", "kb_entries": 16}


def test_as_of_defaults_to_today_and_bad_parameters_are_422(client, monkeypatch):
    from okf_tools import api
    monkeypatch.setattr(api, "today", lambda: JAN)
    r = client.get("/search", params={"q": "price of the ECG-3"}).json()
    assert r["as_of"] == "2027-01-15" and r["hits"][0]["entry_id"] == "price-vireo-ecg-3-2027-q1"
    for params in ({"q": "x", "as_of": "next week"}, {"q": ""}, {}, {"q": "x", "limit": 0}, {"q": "x", "limit": 11}):
        assert client.get("/search", params=params).status_code == 422, params
    assert len(client.get("/search", params={"q": "ECG-3 error", "limit": 2}).json()["hits"]) == 2


def test_entry_is_404_when_unknown_not_yet_or_no_longer_in_force(client):
    assert client.get("/entry/no-such-entry").status_code == 404
    assert client.get("/entry/price-vireo-ecg-3-2027-q1", params={"as_of": "2026-12-05"}).status_code == 404
    assert client.get("/entry/price-vireo-ecg-3-2026-q4", params={"as_of": "2027-01-15"}).status_code == 404
    assert client.get("/entry/price-vireo-ecg-3-2026-q4", params={"as_of": "soon"}).status_code == 422


def test_gaps_are_recorded_once_and_counted(client, tmp_path):
    r = client.post("/gaps", json={"question": "What is the price of the ECG-24?", "lang": "en",
                                   "as_of": "2026-12-05", "transcript_id": "t-81"})
    assert r.status_code == 202
    _matches(r.json(), _schema("/gaps", "post", "202"))
    again = client.post("/gaps", json={"question": "  what is the PRICE of the ecg-24 ", "lang": "en"})
    assert again.json() == {"gap_id": r.json()["gap_id"], "count": 2, "issue_url": None}

    (line,) = (tmp_path / "gaps.jsonl").read_text(encoding="utf-8").splitlines()
    doc = json.loads(line)["doc"]
    # Only the question, its language, the date asked about, a transcript id and a tally.
    assert set(doc) == {"id", "question", "lang", "as_of", "transcript_id", "count", "first_seen",
                        "last_seen", "issue_url"}
    assert doc["question"] == "What is the price of the ECG-24?" and doc["count"] == 2
    assert client.post("/gaps", json={"question": "x"}).status_code == 422
    assert client.post("/gaps", json={"question": " ?! ", "lang": "en"}).status_code == 422
