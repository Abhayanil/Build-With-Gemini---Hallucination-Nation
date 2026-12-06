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
