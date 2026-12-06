from __future__ import annotations

from conftest import DRAFT_OK, VERIFIED, FakeKB, FakeTextModel, chunk

from voice_agent.config import Settings
from voice_agent.live import GeminiTextModel, GroundedAnswerer
from voice_agent.live.answering import (
    DEFAULT_TEXT_MODEL,
    unsupported_numbers,
    verifier_from_settings,
)


async def ask(kb: FakeKB, model: FakeTextModel):
    return await GroundedAnswerer(kb, model).answer(
        "What is the return window?", language="hi", session_id="s1"
    )


async def test_verified_answer_carries_deduplicated_sources():
    kb = FakeKB([chunk("returns-policy"), chunk("returns-policy"), chunk("warranty")])
    model = FakeTextModel({**DRAFT_OK, "used_passage_ids": ["P1", "P2", "P9"]}, VERIFIED)

    result = await ask(kb, model)

    assert result.answered is True
    assert result.answer == "Returns are accepted within 30 days."
    assert [s.entry_id for s in result.sources] == ["returns-policy"]
    assert result.sources[0].version == "1.2.0"
    assert result.sources[0].path == "knowledge/entries/policy/returns-policy.md"
    assert kb.gaps == []
    assert kb.whole_entries is True  # the reader gets full entries, not single sections
    assert len(model.prompts) == 2
    # The verifier sees only the passages the draft cited.
    assert "[P1]" in model.prompts[1] and "[P3]" not in model.prompts[1]


async def test_no_retrieval_logs_gap_without_calling_the_model():
    kb = FakeKB([])
    model = FakeTextModel()

    result = await ask(kb, model)

    assert result.answered is False and result.reason
    assert kb.gaps == [("What is the return window?", "hi", "s1")]
    assert model.prompts == []


async def test_low_scoring_passages_count_as_no_retrieval():
    kb = FakeKB([chunk(score=0.05)])
    result = await ask(kb, FakeTextModel())
    assert result.answered is False
    assert len(kb.gaps) == 1


async def test_draft_not_answerable_logs_gap(kb: FakeKB):
    model = FakeTextModel({"answerable": False, "answer": "", "used_passage_ids": []})
    result = await ask(kb, model)
    assert result.answered is False
    assert len(kb.gaps) == 1
    assert len(model.prompts) == 1


async def test_draft_without_valid_citation_is_rejected(kb: FakeKB):
    model = FakeTextModel({**DRAFT_OK, "used_passage_ids": ["P7"]})
    result = await ask(kb, model)
    assert result.answered is False
    assert len(kb.gaps) == 1


async def test_verifier_rejection_logs_gap(kb: FakeKB):
    model = FakeTextModel(DRAFT_OK, {"supported": False, "unsupported_claims": ["30 days"]})

    result = await ask(kb, model)

    assert result.answered is False
    assert result.answer == "" and result.sources == []
    assert "verification" in result.reason
    assert len(kb.gaps) == 1


async def test_text_model_failure_is_an_honest_unknown(kb: FakeKB):
    result = await ask(kb, FakeTextModel(RuntimeError("boom")))
    assert result.answered is False
    assert len(kb.gaps) == 1


# -- cheaper verifier ---------------------------------------------------------------


async def ask_with(kb: FakeKB, drafter: FakeTextModel, **options):
    return await GroundedAnswerer(kb, drafter, **options).answer(
        "What is the return window?", language="hi", session_id="s1"
    )


async def test_separate_verifier_model_checks_the_draft(kb: FakeKB):
    drafter, verifier = FakeTextModel(DRAFT_OK), FakeTextModel(VERIFIED)

    result = await ask_with(kb, drafter, verifier_model=verifier)

    assert result.answered is True
    assert len(drafter.prompts) == 1 and "ONLY the approved passages" in drafter.prompts[0]
    assert len(verifier.prompts) == 1 and "strict fact checker" in verifier.prompts[0]


async def test_separate_verifier_model_can_still_refuse(kb: FakeKB):
    verifier = FakeTextModel({"supported": False, "unsupported_claims": ["30 days"]})
    result = await ask_with(kb, FakeTextModel(DRAFT_OK), verifier_model=verifier)
    assert result.answered is False and result.answer == ""
    assert len(kb.gaps) == 1


async def test_failing_verifier_model_means_no_answer(kb: FakeKB):
    verifier = FakeTextModel(RuntimeError("model not found"))
    result = await ask_with(kb, FakeTextModel(DRAFT_OK), verifier_model=verifier)
    assert result.answered is False
    assert len(kb.gaps) == 1


def test_unsupported_numbers_compares_figures_not_formatting():
    passages = {"P1": chunk(text="The fee is Rs 1,500 for 30 days. Tolerance is 0.5 mm.")}
    assert unsupported_numbers("It costs 1500 for 30 days, within 0.5 mm.", passages) == set()
    assert unsupported_numbers("It costs 1,500.", passages) == set()
    assert unsupported_numbers("It costs 2,500 for 45 days.", passages) == {"2500", "45"}
    assert unsupported_numbers("Tolerance is 5 mm.", passages) == {"5"}
    assert unsupported_numbers("No figures here.", passages) == set()


async def test_number_check_refuses_a_made_up_figure_without_the_verifier(kb: FakeKB):
    # The passage says 30 days. The draft says 45, and would have fooled this verifier.
    drafter = FakeTextModel({**DRAFT_OK, "answer": "Returns are accepted within 45 days."})
    verifier = FakeTextModel(VERIFIED)

    result = await ask_with(kb, drafter, verifier_model=verifier, number_check=True)

    assert result.answered is False and "verification" in result.reason
    assert verifier.prompts == []
    assert len(kb.gaps) == 1


async def test_number_check_never_replaces_the_verifier(kb: FakeKB):
    # The numbers match, so the draft goes on to the verifier, which still has the last word.
    rejecting = FakeTextModel(DRAFT_OK, {"supported": False, "unsupported_claims": ["x"]})
    assert (await ask_with(kb, rejecting, number_check=True)).answered is False
    assert len(rejecting.prompts) == 2

    passing = FakeTextModel(DRAFT_OK, VERIFIED)
    assert (await ask_with(kb, passing, number_check=True)).answered is True
    assert len(passing.prompts) == 2


def test_verifier_model_comes_from_the_settings():
    base = Settings(_env_file=None, gemini_api_key="k", google_genai_use_vertexai=False)
    assert verifier_from_settings(base) is None

    cheaper = verifier_from_settings(base.model_copy(update={"verifier_model": "x-flash-lite"}))
    assert isinstance(cheaper, GeminiTextModel)
    assert cheaper._model == "x-flash-lite"
    # The drafting model is untouched by the verifier setting.
    assert GeminiTextModel(base.model_copy(update={"verifier_model": "x"}))._model == (
        DEFAULT_TEXT_MODEL
    )
