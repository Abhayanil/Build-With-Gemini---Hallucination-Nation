from __future__ import annotations

from datetime import date

from conftest import DRAFT_OK, VERIFIED, FakeKB, FakeTextModel, chunk

from voice_agent.config import Settings
from voice_agent.live import GeminiTextModel, GroundedAnswerer
from voice_agent.live.answering import (
    DEFAULT_TEXT_MODEL,
    unsupported_numbers,
    verifier_from_settings,
)

TODAY = date(2026, 12, 6)


async def ask(kb: FakeKB, model: FakeTextModel, as_of: date | None = None):
    return await GroundedAnswerer(kb, model, today=lambda: TODAY).answer(
        "What is the return window?", language="hi", session_id="s1", as_of=as_of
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


async def test_searches_for_today_unless_another_day_is_asked_for(kb: FakeKB):
    await ask(kb, FakeTextModel(DRAFT_OK, VERIFIED))
    await ask(kb, FakeTextModel(DRAFT_OK, VERIFIED), as_of=date(2027, 2, 1))

    assert kb.searched_days == [TODAY, date(2027, 2, 1)]


async def test_sources_and_passages_carry_the_effective_window():
    kb = FakeKB([chunk("price-q4", effective_from="2026-10-01", effective_to="2027-06-30")])
    model = FakeTextModel(DRAFT_OK, VERIFIED)

    result = await ask(kb, model)

    source = result.sources[0]
    assert (source.effective_from, source.effective_to) == ("2026-10-01", "2027-06-30")
    # The drafter is told the day it answers for and how long the passage applies. The
    # end is more than the notice period away, so nothing else is looked up.
    assert "must be right on 6 December 2026" in model.prompts[0]
    assert "in force until 30 June 2027)" in model.prompts[0]
    assert kb.searched_days == [TODAY]


async def test_an_entry_ending_soon_is_answered_with_what_replaces_it():
    current = chunk("price-q4", text="Price: 38000.", effective_to="2026-12-31")
    care = chunk("care-notes")
    kb = FakeKB([current, care])
    successor = chunk("price-q1", text="Price: 41500.", effective_from="2027-01-01")
    kb.on_day["2027-01-01"] = [successor, care]
    answer = "It is 38000 now and 41500 from 1 January 2027."
    model = FakeTextModel(
        {"answerable": True, "answer": answer, "used_passage_ids": ["P1", "P3"]}, VERIFIED
    )

    result = await ask(kb, model)

    # Searched again for the day after the current price ends.
    assert kb.searched_days == [TODAY, date(2027, 1, 1)]
    draft, verify = model.prompts
    # The successor is added once, marked as not yet applying; the entry in force on both
    # days is not repeated.
    assert "[P3] Price Q1" in draft and "[P4]" not in draft
    assert "NOT IN FORCE on 6 December 2026: applies only from 1 January 2027" in draft
    assert "in force until 31 December 2026" in draft
    # The verifier sees the same marking, so the change date is checked like any fact.
    assert "applies only from 1 January 2027" in verify
    assert result.answered is True and result.answer == answer
    assert [(s.entry_id, s.effective_from, s.effective_to) for s in result.sources] == [
        ("price-q4", None, "2026-12-31"),
        ("price-q1", "2027-01-01", None),
    ]


async def test_an_answer_built_only_on_a_future_entry_is_refused():
    kb = FakeKB([chunk("price-q4", effective_to="2026-12-31")])
    kb.on_day["2027-01-01"] = [chunk("price-q1", effective_from="2027-01-01")]
    model = FakeTextModel({**DRAFT_OK, "used_passage_ids": ["P2"]}, VERIFIED)

    result = await ask(kb, model)

    assert result.answered is False and "not yet in force" in result.reason
    assert len(model.prompts) == 1  # refused before the verifier is asked
    assert len(kb.gaps) == 1


async def test_a_question_about_a_later_day_is_answered_from_that_days_entries():
    kb = FakeKB([chunk("price-q4", effective_to="2026-12-31")])
    kb.on_day["2027-01-15"] = [chunk("price-q1", effective_from="2027-01-01")]
    model = FakeTextModel(DRAFT_OK, VERIFIED)

    result = await ask(kb, model, as_of=date(2027, 1, 15))

    # On that day the entry is in force: it is the answer, not a notice of a change.
    assert result.answered is True
    assert [s.entry_id for s in result.sources] == ["price-q1"]
    assert "NOT IN FORCE" not in model.prompts[0].split("Passages:")[1]
    assert "must be right on 15 January 2027" in model.prompts[0]


async def test_a_failed_look_ahead_does_not_cost_the_answer():
    class FailsOnLaterDays(FakeKB):
        def search(self, query, *, as_of=None, **kwargs):
            if as_of != TODAY:
                raise RuntimeError("embedding service is down")
            return super().search(query, as_of=as_of, **kwargs)

    kb = FailsOnLaterDays([chunk("price-q4", effective_to="2026-12-31")])

    result = await ask(kb, FakeTextModel(DRAFT_OK, VERIFIED))

    assert result.answered is True
    assert kb.gaps == []


async def test_repository_price_question_gets_next_quarters_price_as_a_notice(tmp_path):
    """End to end over the real entries (offline embedder): Q4 answers, Q1 is the notice."""
    from pathlib import Path

    from voice_agent.kb import HashingEmbedder, LocalKnowledgeBase

    knowledge = Path(__file__).resolve().parents[2] / "knowledge"
    kb = LocalKnowledgeBase(knowledge, tmp_path, HashingEmbedder())
    kb.rebuild_index()
    model = FakeTextModel(DRAFT_OK, VERIFIED)
    # Lexical scores are lower than Gemini's, hence the lower bar.
    answerer = GroundedAnswerer(kb, model, min_score=0.2, today=lambda: TODAY)

    await answerer.answer("Vireo ECG-3 list price", language="en", session_id="s1")

    headers = [line for line in model.prompts[0].splitlines() if line.startswith("[P")]
    assert headers[0].startswith("[P1] Vireo ECG-3 list price 2026 Q4")
    assert headers[0].endswith("in force until 31 December 2026)")
    upcoming = [line for line in headers if "Vireo ECG-3 list price 2027 Q1" in line]
    assert len(upcoming) == 1
    assert upcoming[0].endswith(
        "NOT IN FORCE on 6 December 2026: applies only from 1 January 2027)"
    )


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
