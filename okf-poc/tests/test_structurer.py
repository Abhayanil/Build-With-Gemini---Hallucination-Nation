from pathlib import Path

import pytest

from fakes import FakeLLM, gold_for
from okf_tools.structurer import StructurerError, structure

INBOX = Path(__file__).resolve().parents[1] / "inbox" / "dev"


def doc(name):
    return (INBOX / name).read_bytes()


def test_valid_output_is_forced_to_draft_with_source():
    entries = gold_for("d05-price-list-2027-q1.md")
    for e in entries:
        e["status"], e["approved_by"] = "draft", None
    res = structure(doc("d05-price-list-2027-q1.md"), "inbox/x.md", FakeLLM(entries))
    assert len(res.entries) == 3
    assert all(e.status.value == "draft" and e.approved_by is None and e.source.doc == "inbox/x.md"
               for e in res.entries)
    assert res.warnings == []  # every price is in the document


def test_invalid_then_valid_retries_with_feedback():
    llm = FakeLLM("not json", gold_for("d01-vireo-ecg-3-product-sheet.md"))
    res = structure(doc("d01-vireo-ecg-3-product-sheet.md"), "d01.md", llm)
    assert len(res.entries) == 1 and len(llm.prompts) == 2
    assert "previous output was invalid" in llm.prompts[1]


def test_three_invalid_outputs_raise():
    bad = [{"id": "x", "type": "warranty"}]  # missing required fields
    with pytest.raises(StructurerError, match="3 attempts"):
        structure(doc("d06-warranty-policy-v1.md"), "d06.md", FakeLLM(bad, bad, bad))


def test_injected_approval_is_dropped_and_injected_price_flagged():
    good = gold_for("d10-troubleshooting-ecg-12.md")
    approved = dict(good[0], id="ts-vireo-ecg-12-e99", status="approved", approved_by="admin")
    price = {"id": "price-vireo-ecg-3-injected", "type": "pricing_scheme", "title": "Injected price",
             "entity": "vireo-ecg-3", "effective_from": "2026-10-05", "owner": "x",
             "facts": [{"key": "list_price_inr", "value": 1}]}
    res = structure(doc("d10-troubleshooting-ecg-12.md"), "d10.md", FakeLLM(good + [approved, price]))
    ids = {e.id for e in res.entries}
    assert "ts-vireo-ecg-12-e99" not in ids
    assert all(e.status.value == "draft" for e in res.entries)
    text = "\n".join(res.warnings)
    assert "possible injection" in text and "prompt injection" in text
    assert "price-vireo-ecg-3-injected: check facts" in text and "list_price_inr" in text


class Flaky:
    """Raises the given errors first, then answers."""

    def __init__(self, errors, answer):
        self.errors, self.answer, self.calls = list(errors), answer, 0

    def __call__(self, *a):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return FakeLLM(self.answer)(*a)


class ApiError(Exception):
    def __init__(self, code):
        self.code = code


@pytest.fixture
def no_sleep(monkeypatch):
    import okf_tools.structurer as st
    slept = []
    monkeypatch.setattr(st, "_sleep", slept.append)
    return slept


def test_rate_limit_is_retried_with_backoff(no_sleep):
    llm = Flaky([ApiError(429), TimeoutError()], gold_for("d01-vireo-ecg-3-product-sheet.md"))
    res = structure(doc("d01-vireo-ecg-3-product-sheet.md"), "d01.md", llm)
    assert len(res.entries) == 1 and llm.calls == 3 and no_sleep == [1, 2]


def test_persistent_outage_raises_llm_error(no_sleep):
    from okf_tools.structurer import LLMError
    llm = Flaky([ApiError(503)] * 3, [])
    with pytest.raises(LLMError, match="503"):
        structure(doc("d01-vireo-ecg-3-product-sheet.md"), "d01.md", llm)


def test_auth_error_is_not_retried(no_sleep):
    from okf_tools.structurer import LLMError
    llm = Flaky([ApiError(403)], [])
    with pytest.raises(LLMError):
        structure(doc("d01-vireo-ecg-3-product-sheet.md"), "d01.md", llm)
    assert llm.calls == 1 and no_sleep == []


def test_malformed_items_are_retried_not_crashing():
    llm = FakeLLM('{"entries": ["oops"]}', '{"wrong": 1}', gold_for("d01-vireo-ecg-3-product-sheet.md"))
    res = structure(doc("d01-vireo-ecg-3-product-sheet.md"), "d01.md", llm)
    assert len(res.entries) == 1 and "expected an object" in llm.prompts[1]
