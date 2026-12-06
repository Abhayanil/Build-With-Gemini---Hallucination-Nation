"""The eval script's scoring rules, tested without any network call."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

from voice_agent.contracts import GroundedAnswer, Source
from voice_agent.kb import load_entries

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("run_eval", ROOT / "scripts" / "run_eval.py")
run_eval = importlib.util.module_from_spec(_spec)
sys.modules["run_eval"] = run_eval  # dataclasses look their module up here
_spec.loader.exec_module(run_eval)


def answer(text: str, entry_id: str = "warranty-policy") -> GroundedAnswer:
    source = Source(entry_id=entry_id, title="t", version="1.0.0", path="p")
    return GroundedAnswer(answered=True, answer=text, sources=[source])


REFUSAL = GroundedAnswer(answered=False, reason="No relevant approved passage found.")


def test_numbers_match_as_whole_numbers_ignoring_commas():
    assert run_eval.contains_fact("It costs Rs 8,999 per year.", "8999")
    assert run_eval.contains_fact("A full charge takes 2.5 hours.", "2.5")
    assert not run_eval.contains_fact("It costs Rs 14,999.", "4999")
    assert not run_eval.contains_fact("Above 55 degrees.", "5")
    assert run_eval.contains_fact("Hold it for 2 seconds.", "2")


def test_answerable_question_needs_the_right_source_and_every_fact():
    case = {"source": ["warranty-policy"], "expect": [["24"], ["invoice", "purchase"]]}
    assert run_eval.score(case, answer("24 months from the invoice date."))[0]
    assert not run_eval.score(case, answer("24 months."))[0]
    assert not run_eval.score(case, answer("24 months from the invoice date.", "other"))[0]
    assert not run_eval.score(case, REFUSAL)[0]


def test_question_outside_the_knowledge_base_must_be_refused():
    case = {"source": [], "expect": []}
    assert run_eval.score(case, REFUSAL)[0]
    assert not run_eval.score(case, answer("Rs 70,000."))[0]


def test_question_set_only_cites_approved_entries():
    entries, _ = load_entries(ROOT / "knowledge")
    approved = {entry.id for entry in entries if entry.status == "approved"}
    cases = yaml.safe_load((ROOT / "evals" / "questions.yaml").read_text(encoding="utf-8"))
    cited = {entry_id for case in cases for entry_id in case["source"]}
    assert cited <= approved
    assert any(not case["source"] for case in cases)
