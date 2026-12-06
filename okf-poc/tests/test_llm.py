"""The Gemini settings the structurer sends. No network: the SDK is replaced by a recorder."""
import sys
import types as pytypes

import pytest

from fakes import GOLD
from okf.schema import EntryType, Provenance, RelationKind
from okf_tools import llm

ENV = ("GEMINI_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION",
       "TEXT_LOCATION", "STRUCTURER_LOCATION", "STRUCTURER_MODEL", "STRUCTURER_THINKING_BUDGET",
       "STRUCTURER_RESPONSE_SCHEMA")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)


def test_defaults_are_flash_in_mumbai_with_thinking_off():
    assert (llm.model_name(), llm.location(), llm.thinking_budget()) == ("gemini-3.5-flash", "asia-south1", 0)


def test_env_overrides_and_quotes(monkeypatch):
    monkeypatch.setenv("STRUCTURER_MODEL", '"gemini-x"')
    monkeypatch.setenv("STRUCTURER_THINKING_BUDGET", "'512'")
    monkeypatch.setenv("TEXT_LOCATION", "europe-west4")
    assert (llm.model_name(), llm.location(), llm.thinking_budget()) == ("gemini-x", "europe-west4", 512)
    monkeypatch.setenv("STRUCTURER_LOCATION", " us-central1 ")
    assert llm.location() == "us-central1"


def test_empty_and_bad_values_fall_back_to_defaults(monkeypatch):
    monkeypatch.setenv("STRUCTURER_MODEL", "")  # as left blank in .env
    monkeypatch.setenv("STRUCTURER_LOCATION", '""')
    monkeypatch.setenv("STRUCTURER_THINKING_BUDGET", "lots")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")  # the Live model's region; not ours
    assert (llm.model_name(), llm.location(), llm.thinking_budget()) == ("gemini-3.5-flash", "asia-south1", 0)


def test_configured_reads_quoted_values(monkeypatch):
    assert not llm.configured()
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", '"true"')
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "'demo'")
    assert llm.configured()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", '""')
    assert not llm.configured()


def test_generation_config(monkeypatch):
    cfg = llm.generation_config("SYS")
    assert cfg["system_instruction"] == "SYS" and cfg["temperature"] == 0
    assert cfg["response_mime_type"] == "application/json"
    assert cfg["response_json_schema"] is llm.ENTRIES_SCHEMA
    assert cfg["thinking_config"] == {"thinking_budget": 0}
    monkeypatch.setenv("STRUCTURER_THINKING_BUDGET", "-1")
    monkeypatch.setenv("STRUCTURER_RESPONSE_SCHEMA", "off")
    cfg = llm.generation_config("SYS")
    assert "response_json_schema" not in cfg and cfg["thinking_config"] == {"thinking_budget": -1}


def _entry_schema():
    return llm.ENTRIES_SCHEMA["properties"]["entries"]["items"]


def test_schema_matches_the_entry_model():
    props = _entry_schema()["properties"]
    assert props["type"]["enum"] == [t.value for t in EntryType]
    assert props["relations"]["items"]["properties"]["kind"]["enum"] == [k.value for k in RelationKind]
    assert props["facts"]["items"]["properties"]["provenance"]["enum"] == [p.value for p in Provenance]
    # the system sets these; the model must not be offered them
    assert not {"status", "approved_by", "version", "source", "review_by"} & set(props)
    assert set(_entry_schema()["required"]) <= set(props)


SUPPORTED = {"type", "description", "enum", "items", "properties", "required", "anyOf"}


def _keywords(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            out.add(k)
            for child in (v.values() if k == "properties" else [v]):
                _keywords(child, out)
    elif isinstance(node, list):
        for x in node:
            _keywords(x, out)
    return out


def test_schema_uses_only_keywords_gemini_documents():
    assert _keywords(llm.ENTRIES_SCHEMA, set()) <= SUPPORTED


def test_every_gold_entry_fits_the_schema():
    props = _entry_schema()["properties"]
    fact_props = props["facts"]["items"]["properties"]
    for e in GOLD["entries"]:
        model_fields = set(e) - {"status", "version", "source"}
        assert model_fields <= set(props), e["id"]
        assert set(_entry_schema()["required"]) <= model_fields | {"body"}, e["id"]
        for f in e["facts"]:
            assert set(f) <= set(fact_props), e["id"]


class _Recorder:
    """Stands in for google.genai: records how the client and the request are built."""

    def __init__(self):
        self.client_kwargs, self.requests = None, []
        self.models = self

    def Client(self, **kw):
        self.client_kwargs = kw
        return self

    def generate_content(self, **kw):
        self.requests.append(kw)
        return pytypes.SimpleNamespace(text='{"entries": []}')


@pytest.fixture
def sdk(monkeypatch):
    rec = _Recorder()
    genai = pytypes.ModuleType("google.genai")
    genai.Client = rec.Client
    t = pytypes.ModuleType("google.genai.types")
    t.Part = pytypes.SimpleNamespace(from_text=lambda text: ("text", text),
                                     from_bytes=lambda data, mime_type: ("bytes", data, mime_type))
    t.Content = lambda role, parts: {"role": role, "parts": parts}
    t.GenerateContentConfig = lambda **kw: kw
    genai.types = t
    google = pytypes.ModuleType("google")
    google.genai = genai
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", t)
    return rec


def test_vertex_client_uses_the_structurer_region_and_model(sdk, monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    call = llm.gemini()
    assert sdk.client_kwargs == {"vertexai": True, "project": "demo-project", "location": "asia-south1"}
    assert call("SYS", "PROMPT", b"the text", "text/markdown") == '{"entries": []}'
    req = sdk.requests[0]
    assert req["model"] == "gemini-3.5-flash"
    assert req["config"]["thinking_config"] == {"thinking_budget": 0}
    assert req["config"]["response_json_schema"] is llm.ENTRIES_SCHEMA
    assert req["contents"][0]["parts"] == [("text", "PROMPT\n<document>\nthe text\n</document>")]


def test_api_key_client_and_pdf_parts(sdk, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", '"test-key"')
    monkeypatch.setenv("STRUCTURER_MODEL", "gemini-other")
    call = llm.gemini()
    assert sdk.client_kwargs == {"api_key": "test-key"}
    call("SYS", "PROMPT", b"%PDF", "application/pdf")
    assert sdk.requests[0]["model"] == "gemini-other"
    assert sdk.requests[0]["contents"][0]["parts"][1] == ("bytes", b"%PDF", "application/pdf")


def test_real_sdk_accepts_the_config():
    """Runs only where google-genai is installed. Builds the config object; sends nothing."""
    types = pytest.importorskip("google.genai.types")
    cfg = types.GenerateContentConfig(**llm.generation_config("SYS"))
    assert cfg.thinking_config.thinking_budget == 0
    assert cfg.response_json_schema == llm.ENTRIES_SCHEMA and cfg.response_schema is None


def test_dotenv_handles_quotes_comments_and_export(tmp_path, monkeypatch):
    from okf_tools import server
    (tmp_path / ".env").write_text(
        'OKF_Q1="quoted"  # the model\n'
        "OKF_Q2='single # kept'\n"
        "OKF_Q3=plain # comment\n"
        "export OKF_Q4=\"exported\"\n"
        "OKF_Q5=a#b\n"
        'OKF_Q6=""\n'
        "OKF_Q7=\n"
        '# OKF_Q8="x"\n')
    names = [f"OKF_Q{i}" for i in range(1, 9)]
    for k in names:
        monkeypatch.delenv(k, raising=False)
    try:
        server._load_dotenv(tmp_path / ".env")
        import os
        assert [os.environ.get(k) for k in names] == [
            "quoted", "single # kept", "plain", "exported", "a#b", "", "", None]
    finally:
        import os
        for k in names:
            os.environ.pop(k, None)
