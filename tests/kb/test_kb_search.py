from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from conftest import REPO_KNOWLEDGE, WriteEntry
from google.genai import errors as genai_errors
from google.genai import types

from voice_agent.config import Settings
from voice_agent.contracts import EntryStatus, KnowledgeBase
from voice_agent.kb import (
    DEFAULT_EMBEDDING_MODEL,
    VERTEX_EMBEDDING_MODEL,
    GeminiEmbedder,
    HashingEmbedder,
    IndexMismatchError,
    LocalKnowledgeBase,
    build_knowledge_base,
    make_embedder,
    parse_entry,
)
from voice_agent.kb.embedders import QUERY_RETRY_SECONDS


def make_kb(knowledge_dir: Path, tmp_path: Path, dimensions: int = 1024) -> LocalKnowledgeBase:
    return LocalKnowledgeBase(knowledge_dir, tmp_path / "data", HashingEmbedder(dimensions))


def test_implements_the_contract(sample_kb: LocalKnowledgeBase) -> None:
    assert isinstance(sample_kb, KnowledgeBase)


def test_hashing_embedder_is_deterministic_and_normalised() -> None:
    first = HashingEmbedder().embed_query("Fault code E-101 lead off")
    second = HashingEmbedder().embed_documents(["Fault code E-101 lead off"])[0]

    assert first == second
    assert sum(value * value for value in first) == pytest.approx(1.0)
    assert HashingEmbedder().embed_query("") == [0.0] * 1024


@pytest.mark.parametrize(
    ("query", "expected_entry", "expected_fact"),
    [
        ("How do I fix fault code E-101?", "fault-e-101-lead-off", "50 kilo-ohms"),
        ("Device shows E-204 and the battery is hot", "fault-e-204-battery-temperature", "55"),
        ("E-310 printer paper jam", "fault-e-310-printer-jam", "TP-80"),
        ("What is the price of the Suraksha Premium plan?", "service-plans-2026", "14,999"),
        ("Who is eligible for the Gramin Clinic Sahayata subsidy?", "gramin-clinic-subsidy", "10"),
        ("How long is the warranty period for the battery pack?", "warranty-policy", "12 months"),
        ("What is the battery runtime and charging time?", "pulsekit-p12-specs", "2.5 hours"),
        ("Can an opened device be returned for a refund?", "return-and-replacement-policy", "15"),
    ],
)
def test_sample_queries_return_the_right_entry_first(
    sample_kb: LocalKnowledgeBase, query: str, expected_entry: str, expected_fact: str
) -> None:
    results = sample_kb.search(query)

    assert results[0].entry_id == expected_entry
    assert any(expected_fact in chunk.text for chunk in results if chunk.entry_id == expected_entry)


def test_results_are_best_first_with_scores_in_unit_range(sample_kb: LocalKnowledgeBase) -> None:
    results = sample_kb.search("warranty claim for a damaged patient cable", top_k=6)

    assert len(results) == 6
    scores = [chunk.score for chunk in results]
    assert scores == sorted(scores, reverse=True)
    assert all(0.0 <= score <= 1.0 for score in scores)
    assert scores[0] > 0.0
    top = results[0]
    assert top.path.startswith("knowledge/entries/") and top.path.endswith(f"{top.entry_id}.md")
    assert top.title and top.version and top.category


def test_draft_and_retired_sample_entries_are_never_returned(
    sample_kb: LocalKnowledgeBase,
) -> None:
    excluded = {"fault-e-415-bluetooth-pairing", "service-plans-2025"}
    queries = [
        "E-415 Bluetooth pairing failure hold the pairing button",
        "Suraksha Basic plan price 3,999 per year 2025",
    ]
    for query in queries:
        results = sample_kb.search(query, top_k=50)
        assert results
        assert excluded.isdisjoint(chunk.entry_id for chunk in results)
        assert all("3,999" not in chunk.text and "purple" not in chunk.text for chunk in results)


def test_only_approved_entries_are_indexed(
    knowledge_dir: Path, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("live", body="## Zebra\n\nThe zebra procedure is approved.")
    write_entry("pending", status="draft", approved_by=None, body="## Zebra\n\nZebra draft text.")
    write_entry("old", status="retired", body="## Zebra\n\nZebra retired text.")
    kb = make_kb(knowledge_dir, tmp_path)

    assert kb.rebuild_index() == (1, 1)
    assert {chunk.entry_id for chunk in kb.search("zebra", top_k=10)} == {"live"}


def test_category_filter(sample_kb: LocalKnowledgeBase) -> None:
    query = "battery replacement price"
    assert len({chunk.category for chunk in sample_kb.search(query, top_k=20)}) > 1

    for category in ("policy", "pricing", "troubleshooting"):
        results = sample_kb.search(query, top_k=20, category=category)
        assert results
        assert {chunk.category for chunk in results} == {category}

    assert sample_kb.search(query, category="no-such-category") == []


def test_blank_query_returns_nothing(sample_kb: LocalKnowledgeBase) -> None:
    assert sample_kb.search("   ") == []


def test_rebuild_is_idempotent_and_drops_removed_entries(
    knowledge_dir: Path, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("keep", body="## Alpha\n\nAlpha text.\n\n## Beta\n\nBeta text.")
    gone = write_entry("gone", body="## Quokka\n\nQuokka text.")
    kb = make_kb(knowledge_dir, tmp_path)

    assert kb.rebuild_index() == (2, 3)
    assert kb.rebuild_index() == (2, 3)
    assert len(kb.search("alpha beta quokka", top_k=10)) == 3

    gone.unlink()
    assert kb.rebuild_index() == (1, 2)
    assert {chunk.entry_id for chunk in kb.search("quokka", top_k=10)} == {"keep"}


def test_embedder_mismatch_is_detected(
    knowledge_dir: Path, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("one")
    make_kb(knowledge_dir, tmp_path, dimensions=1024).rebuild_index()
    other = make_kb(knowledge_dir, tmp_path, dimensions=256)

    with pytest.raises(IndexMismatchError, match="hashing-1024.*hashing-256.*build_index"):
        other.search("anything")


def test_search_without_an_index_says_how_to_build_it(knowledge_dir: Path, tmp_path: Path) -> None:
    with pytest.raises(IndexMismatchError, match="build_index"):
        make_kb(knowledge_dir, tmp_path).search("anything")


def test_factory_uses_offline_embedder_and_builds_missing_index(
    knowledge_dir: Path, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("factory-made", body="## Wombat\n\nWombat text.")
    settings = Settings(
        _env_file=None,
        gemini_api_key="",
        google_genai_use_vertexai=False,
        knowledge_dir=knowledge_dir,
        data_dir=tmp_path / "data",
    )
    kb = build_knowledge_base(settings)

    assert (tmp_path / "data" / "index").is_dir()
    assert kb.search("wombat")[0].entry_id == "factory-made"
    # A second process reuses the persisted index instead of rebuilding it.
    assert build_knowledge_base(settings).search("wombat")[0].entry_id == "factory-made"


def test_log_gap_appends_json_lines(knowledge_dir: Path, tmp_path: Path) -> None:
    kb = make_kb(knowledge_dir, tmp_path)
    first = kb.log_gap("PulseKit ka MRI mode kahan hai?", language="hi", session_id="s-1")
    second = kb.log_gap("Is there a paediatric cable?", language="en")

    lines = (tmp_path / "data" / "gaps.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert [record["id"] for record in records] == [first.id, second.id]
    assert first.id != second.id
    assert records[0]["question"] == "PulseKit ka MRI mode kahan hai?"
    assert records[0]["language"] == "hi" and records[0]["session_id"] == "s-1"
    assert records[1]["session_id"] is None
    assert records[0]["created_at"]


def test_capture_tip_writes_a_draft_that_is_never_indexed(
    knowledge_dir: Path, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("approved-one", body="## Notes\n\nApproved text.")
    kb = make_kb(knowledge_dir, tmp_path)
    text = "Tip: warming the xylophone electrode gel helps in winter: it sticks better."
    tip = kb.capture_tip(text, language="en", session_id="s-9")

    file = knowledge_dir / "drafts" / f"{tip.id}.md"
    assert file.is_file()
    assert tip.path == f"knowledge/drafts/{tip.id}.md"
    assert tip.text == text and tip.session_id == "s-9"

    draft = parse_entry(file, root=knowledge_dir.parent)
    assert draft.id == tip.id
    assert draft.status is EntryStatus.DRAFT
    assert draft.approved_by is None
    assert draft.body == text
    assert draft.language == "en"

    assert kb.capture_tip(text, language="en").id != tip.id
    kb.rebuild_index()
    assert load_ids(kb) == {"approved-one"}


def load_ids(kb: LocalKnowledgeBase) -> set[str]:
    return {chunk.entry_id for chunk in kb.search("xylophone electrode gel notes", top_k=50)}


class FakeModels:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def embed_content(self, *, model: str, contents: list, config: types.EmbedContentConfig):
        self.calls.append({"model": model, "contents": contents, "config": config})
        return types.EmbedContentResponse(
            embeddings=[types.ContentEmbedding(values=[3.0, 4.0]) for _ in contents]
        )


class FakeClient:
    def __init__(self) -> None:
        self.models = FakeModels()


def test_gemini_embedder_batches_sets_task_type_and_normalises() -> None:
    client = FakeClient()
    embedder = GeminiEmbedder(client, "gemini-embedding-001", batch_size=2)  # type: ignore[arg-type]

    assert embedder.name == "gemini:gemini-embedding-001:768"
    assert embedder.embed_documents(["a", "b", "c"]) == [[0.6, 0.8]] * 3
    assert embedder.embed_query("q") == [0.6, 0.8]

    calls = client.models.calls
    assert [call["contents"] for call in calls] == [["a", "b"], ["c"], ["q"]]
    assert [call["config"].task_type for call in calls] == [
        "RETRIEVAL_DOCUMENT",
        "RETRIEVAL_DOCUMENT",
        "RETRIEVAL_QUERY",
    ]
    assert all(call["config"].output_dimensionality == 768 for call in calls)


def test_gemini_embedding_2_uses_prefixes_and_one_content_per_text() -> None:
    client = FakeClient()
    embedder = GeminiEmbedder(client, "gemini-embedding-2")  # type: ignore[arg-type]
    embedder.embed_documents(["doc one", "doc two"])
    embedder.embed_query("a question")

    documents, query = client.models.calls
    assert [content.parts[0].text for content in documents["contents"]] == [
        "title: none | text: doc one",
        "title: none | text: doc two",
    ]
    assert query["contents"][0].parts[0].text == "task: search result | query: a question"
    assert documents["config"].task_type is None and query["config"].task_type is None


def test_make_embedder_picks_backend_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    offline = Settings(_env_file=None, gemini_api_key="", google_genai_use_vertexai=False)
    assert isinstance(make_embedder(offline), HashingEmbedder)

    regions: list[str | None] = []

    def fake_client(settings: Settings, *, location: str | None = None) -> FakeClient:
        regions.append(location)
        return FakeClient()

    monkeypatch.setattr("voice_agent.kb.embedders.make_client", fake_client)
    with_key = make_embedder(Settings(_env_file=None, gemini_api_key="test-key"))
    assert with_key.name == f"gemini:{DEFAULT_EMBEDDING_MODEL}:768"

    vertex = make_embedder(
        Settings(_env_file=None, google_genai_use_vertexai=True, google_cloud_project="demo")
    )
    assert vertex.name == f"gemini:{VERTEX_EMBEDDING_MODEL}:768"
    vertex.embed_documents(["a", "b"])
    assert [call["contents"] for call in vertex._client.models.calls] == [["a"], ["b"]]  # type: ignore[attr-defined]

    override = Settings(_env_file=None, gemini_api_key="test-key", embedding_model="custom-model")
    assert make_embedder(override).name == "gemini:custom-model:768"

    # Embeddings are made in Mumbai unless told otherwise; empty falls back to the main region.
    assert regions == ["asia-south1"] * 3
    make_embedder(Settings(_env_file=None, gemini_api_key="k", embedding_location=""))
    assert regions[-1] is None


class Clock:
    """Stands in for `time` in the embedder: sleeping only moves the clock."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FailingModels(FakeModels):
    """Fails the first `failures` calls with an API error, each taking `seconds`."""

    def __init__(self, clock: Clock, failures: int, *, code: int = 429, seconds: float = 0.0):
        super().__init__()
        self.clock, self.failures, self.code, self.seconds = clock, failures, code, seconds

    def embed_content(self, **kwargs):
        self.clock.now += self.seconds
        if len(self.calls) < self.failures:
            self.calls.append(kwargs)
            raise genai_errors.APIError(self.code, {"error": {"message": "try later"}})
        return super().embed_content(**kwargs)


def failing_embedder(
    monkeypatch: pytest.MonkeyPatch, failures: int, **how
) -> tuple[GeminiEmbedder, Clock]:
    clock = Clock()
    monkeypatch.setattr("voice_agent.kb.embedders.time", clock)
    client = FakeClient()
    client.models = FailingModels(clock, failures, **how)
    return GeminiEmbedder(client, "gemini-embedding-001"), clock  # type: ignore[arg-type]


def test_query_embedding_gives_up_within_a_few_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    embedder, clock = failing_embedder(monkeypatch, failures=99)

    with pytest.raises(genai_errors.APIError):
        embedder.embed_query("q")

    # Two short waits, then the error: the caller is a person waiting for a spoken answer.
    assert clock.sleeps == [0.5, 1.0]
    assert clock.now <= QUERY_RETRY_SECONDS


def test_query_embedding_still_rides_out_a_brief_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    embedder, _clock = failing_embedder(monkeypatch, failures=2, code=503)
    assert embedder.embed_query("q") == [0.6, 0.8]


def test_slow_failures_count_against_the_query_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each failed request itself took 1.5 s, so one retry is all there is time for.
    embedder, clock = failing_embedder(monkeypatch, failures=99, seconds=1.5)

    with pytest.raises(genai_errors.APIError):
        embedder.embed_query("q")

    assert clock.sleeps == [0.5]


def test_document_embedding_keeps_its_long_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    embedder, clock = failing_embedder(monkeypatch, failures=7)

    assert embedder.embed_documents(["a"]) == [[0.6, 0.8]]
    assert clock.sleeps == [0.5, 1.0, 2.0, 4.0, 4.0, 4.0, 4.0]


def test_a_refused_request_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    embedder, clock = failing_embedder(monkeypatch, failures=99, code=400)

    with pytest.raises(genai_errors.APIError):
        embedder.embed_query("q")

    assert clock.sleeps == []


def test_search_results_carry_their_origin_system(sample_kb):
    hits = sample_kb.search("noisy ECG trace on inverter or generator power", top_k=1)
    assert hits[0].entry_id == "ticket-noisy-trace-on-inverter-power"
    assert hits[0].source_type == "ticket"
    assert hits[0].source_ref == "TKT-2291"


def test_sample_knowledge_spans_documents_tickets_wiki_and_chat(sample_kb):
    kinds = {
        hit.source_type
        for query in ("fault code E-101", "faded printouts", "field visit checklist", "monsoon tip")
        for hit in sample_kb.search(query, top_k=1)
    }
    assert kinds == {"document", "ticket", "wiki", "chat"}


def test_whole_entries_returns_each_matching_entry_once_with_its_full_text(
    knowledge_dir, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry(
        "returns",
        body="Rules for wombat returns.\n\n## Window\n\nTen days.\n\n## Fee\n\nFifteen percent.",
    )
    write_entry("other", body="Nothing relevant here.\n\n## More\n\nStill nothing.")
    kb = make_kb(knowledge_dir, tmp_path)
    kb.rebuild_index()

    # Only the introduction mentions wombats; the facts sit in sections that do not.
    sections = kb.search("wombat", top_k=1)
    assert "Ten days" not in sections[0].text

    hits = kb.search("wombat", top_k=4, whole_entries=True)
    assert [hit.entry_id for hit in hits] == ["returns", "other"]
    assert hits[0].score == sections[0].score
    assert hits[0].text == (
        "# Title of returns\n\nRules for wombat returns.\n\n"
        "## Window\n\nTen days.\n\n## Fee\n\nFifteen percent."
    )
    assert kb.search("   ", whole_entries=True) == []


def test_search_serves_only_entries_in_force_on_the_day(
    knowledge_dir, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("price-q4", body="Quokka price: 38000.", effective_to="2026-12-31")
    write_entry("price-q1", body="Quokka price: 41500.", effective_from="2027-01-01")
    write_entry("always", body="Quokka care notes.")
    kb = make_kb(knowledge_dir, tmp_path)
    assert kb.rebuild_index() == (3, 3)

    def served(day: str) -> set[str]:
        hits = kb.search("quokka", top_k=10, as_of=date.fromisoformat(day), whole_entries=True)
        return {hit.entry_id for hit in hits}

    assert served("2026-12-31") == {"price-q4", "always"}
    assert served("2027-01-01") == {"price-q1", "always"}
    # The window also holds together with a category filter.
    assert kb.search("quokka", category="product", as_of=date(2027, 1, 1))
    assert kb.search("quokka", category="pricing", as_of=date(2027, 1, 1)) == []


def test_repository_knowledge_never_serves_an_expired_or_future_entry(repo_kb) -> None:
    def price_entries(day: str) -> set[str]:
        hits = repo_kb.search(
            "Cardiora Pulse-3 list price", top_k=50, as_of=date.fromisoformat(day)
        )
        return {hit.entry_id for hit in hits if hit.entry_id.startswith("price-cardiora-pulse-3")}

    assert price_entries("2026-12-06") == {"price-cardiora-pulse-3-2026-q4"}
    assert price_entries("2027-01-15") == {"price-cardiora-pulse-3-2027-q1"}
    # The warranty that was replaced on 1 November 2026 is no longer served.
    warranties = repo_kb.search("Cardiora Pulse-3 warranty", top_k=50, as_of=date(2026, 12, 6))
    assert "warranty-cardiora-pulse-3-v1" not in {hit.entry_id for hit in warranties}
    # The Pulse-12 price with the typo was corrected, so it is never served.
    for day in ("2026-10-15", "2026-12-06"):
        hits = repo_kb.search("Cardiora Pulse-12 price", top_k=50, as_of=date.fromisoformat(day))
        assert "price-cardiora-pulse-12-2026-q4" not in {hit.entry_id for hit in hits}
        assert all("185000" not in hit.text for hit in hits)


def test_results_carry_the_effective_window(
    knowledge_dir, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry(
        "price-q4", body="Quokka price.", effective_from="2026-10-01", effective_to="2026-12-31"
    )
    write_entry("always", body="Quokka care notes.")
    kb = make_kb(knowledge_dir, tmp_path)
    kb.rebuild_index()

    for whole in (False, True):
        hits = kb.search("quokka", top_k=10, as_of=date(2026, 12, 6), whole_entries=whole)
        windows = {hit.entry_id: (hit.effective_from, hit.effective_to) for hit in hits}
        assert windows == {"price-q4": ("2026-10-01", "2026-12-31"), "always": (None, None)}


def test_an_index_built_before_effective_windows_is_searched_without_them(
    knowledge_dir, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("price-q4", body="Quokka price.", effective_to="2026-12-31")
    kb = make_kb(knowledge_dir, tmp_path)
    kb.rebuild_index()
    # Rewrite the collection the way an older build left it: no flag, no window metadata.
    client = kb.index._client
    stored = client.get_collection("knowledge").get(
        include=["documents", "metadatas", "embeddings"]
    )
    client.delete_collection("knowledge")
    old = client.create_collection(
        "knowledge", metadata={"hnsw:space": "cosine", "embedder": HashingEmbedder().name}
    )
    old.add(
        ids=stored["ids"],
        documents=stored["documents"],
        embeddings=stored["embeddings"],
        metadatas=[
            {k: v for k, v in meta.items() if k not in ("eff_from", "eff_to")}
            for meta in stored["metadatas"]
        ],
    )

    hits = kb.search("quokka", as_of=date(2027, 6, 1))

    assert [hit.entry_id for hit in hits] == ["price-q4"]  # no date filter to apply
    assert (hits[0].effective_from, hits[0].effective_to) == (None, None)


def test_results_carry_the_entrys_typed_facts(
    knowledge_dir, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry(
        "price-q4",
        body="Quokka price.\n\n## Terms\n\nQuokka payment terms.",
        facts="{list_price_inr: 38000, in_stock: true, charge_hours: 2.5, fault_code: E34}",
        fact_units="{list_price_inr: INR}",
    )
    write_entry("plain", body="Quokka care notes.")
    kb = make_kb(knowledge_dir, tmp_path)
    kb.rebuild_index()

    for whole in (False, True):
        hits = kb.search("quokka", top_k=10, whole_entries=whole)
        facts = {hit.entry_id: hit.facts for hit in hits}
        # Typed as written: a whole number stays an int, true stays a boolean.
        assert facts["price-q4"] == {
            "list_price_inr": 38000,
            "in_stock": True,
            "charge_hours": 2.5,
            "fault_code": "E34",
        }
        assert type(facts["price-q4"]["list_price_inr"]) is int
        assert facts["price-q4"]["in_stock"] is True
        assert facts["plain"] == {}
        # Every passage of the entry carries them, with the units.
        assert all(hit.fact_units == {"list_price_inr": "INR"} for hit in hits if hit.facts)


def test_repository_price_entry_is_found_with_its_exact_price(repo_kb) -> None:
    (top, *_rest) = repo_kb.search("Cardiora Pulse-3 list price", top_k=1, as_of=date(2026, 12, 6))

    assert top.entry_id == "price-cardiora-pulse-3-2026-q4"
    assert top.facts == {"list_price_inr": 28000} and top.fact_units == {"list_price_inr": "INR"}


def test_an_entry_written_by_hand_has_no_typed_facts_and_that_is_fine(sample_kb) -> None:
    (team, *_rest) = sample_kb.search("PulseKit P12 with printer list price", top_k=1)
    assert team.entry_id == "device-pricing" and team.facts == {}


def test_an_index_built_before_facts_is_searched_without_them(
    knowledge_dir, write_entry: WriteEntry, tmp_path: Path
) -> None:
    write_entry("price-q4", body="Quokka price.", facts="{list_price_inr: 38000}")
    kb = make_kb(knowledge_dir, tmp_path)
    kb.rebuild_index()
    collection = kb.index._client.get_collection("knowledge")
    stored = collection.get(include=["documents", "metadatas", "embeddings"])
    collection.delete(ids=stored["ids"])
    collection.add(
        ids=stored["ids"],
        documents=stored["documents"],
        embeddings=stored["embeddings"],
        metadatas=[
            {k: v for k, v in meta.items() if not k.endswith("_json")}
            for meta in stored["metadatas"]
        ],
    )

    (hit,) = kb.search("quokka")

    assert hit.entry_id == "price-q4" and hit.facts == {} and hit.fact_units == {}


def test_facts_that_are_not_a_mapping_are_reported_not_loaded(
    knowledge_dir, write_entry: WriteEntry
) -> None:
    from voice_agent.kb import load_entries

    write_entry("bad", facts="[38000]")

    entries, errors = load_entries(knowledge_dir)

    assert entries == []
    assert len(errors) == 1 and "bad.md: facts" in errors[0]


def test_eval_questions_still_find_their_source_entry(repo_kb) -> None:
    """A guard on what the sync writes into entry bodies (the "About:" line, the Facts
    section): with the offline embedder, most answerable questions in evals/questions.yaml
    find an accepted source in the top four entries on the day they are asked. Says
    nothing about Gemini embeddings."""
    import yaml

    file = REPO_KNOWLEDGE.parent / "evals" / "questions.yaml"
    cases = [case for case in yaml.safe_load(file.read_text(encoding="utf-8")) if case["source"]]
    found = first = 0
    for case in cases:
        as_of = date.fromisoformat(str(case.get("as_of", "2026-12-06")))
        hits = repo_kb.search(case["q"], top_k=4, whole_entries=True, as_of=as_of)
        ids = [hit.entry_id for hit in hits]
        found += any(entry_id in case["source"] for entry_id in ids)
        first += bool(ids) and ids[0] in case["source"]

    assert len(cases) == 32
    assert (found, first) >= (28, 24), (found, first)
