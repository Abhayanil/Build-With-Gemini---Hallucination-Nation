from __future__ import annotations

from conftest import DRAFT_OK, VERIFIED, FakeKB, FakeTextModel, chunk

from voice_agent.live import GroundedAnswerer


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
