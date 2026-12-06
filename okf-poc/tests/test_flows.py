"""Replays inbox/test-flows/ in order: intake, then a simulated merge + approval of each PR."""
from datetime import date
from pathlib import Path

import pytest

from okf import Status, dump_entry, eligible, load_corpus
from okf_tools.intake import run_intake
from okf_tools.structurer import EntriesInvalid

FLOWS = Path(__file__).resolve().parents[1] / "inbox" / "test-flows"


def merge_and_approve(it, kb, by="maintainer"):
    """What a merge plus the (not yet built) approval step will do: write files, drafts become approved."""
    for rel, content in it.files.items():
        if rel.startswith("kb/"):
            p = kb / rel[3:]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
    for d in it.drafts:
        p = kb / f"{d.type.value}/{d.id}.md"
        p.write_text(dump_entry(d.model_copy(update={"status": Status.approved, "approved_by": by})))


def step(name, kb):
    return run_intake((FLOWS / name).read_bytes(), name, kb, llm=None)


def price(kb, entity, day):
    hits = [e for e in load_corpus(kb) if e.entity == entity and e.fact("list_price_inr") is not None
            and eligible(e, date.fromisoformat(day))]
    assert len(hits) == 1, [e.id for e in hits]
    return hits[0].fact("list_price_inr")


def test_full_flow(tmp_path):
    kb = tmp_path
    for name in ["01-product-specs.md", "02-price-list-2026-q4.md", "03-warranty-pulse-3-v1.md",
                 "04-troubleshooting-pulse-3.md", "05-rural-clinic-scheme.md"]:
        it = step(name, kb)
        assert not it.blocked and not it.conflicts and it.mode == "entries", (name, it.problems)
        merge_and_approve(it, kb)
    assert len(load_corpus(kb)) == 11

    it = step("06-price-list-2027-q1.md", kb)  # dated replacement
    assert {new.id: str(new.effective_to) for _, new in it.updates} == {
        "price-cardiora-pulse-3-2026-q4": "2026-12-31", "price-cardiora-pulse-12-2026-q4": "2026-12-31",
        "price-cardiora-hub-2026-q4": "2026-12-31"}
    merge_and_approve(it, kb)
    assert price(kb, "cardiora-pulse-3", "2026-12-15") == 38500
    assert price(kb, "cardiora-pulse-3", "2027-01-15") == 41000

    it = step("07-warranty-pulse-3-v2.md", kb)
    [(_, v1)] = it.updates
    assert str(v1.effective_to) == "2026-10-31"
    merge_and_approve(it, kb)

    it = step("08-price-correction-pulse-12-2026-q4.md", kb)  # correction
    [(_, old)] = it.updates
    assert old.status == Status.superseded and not it.conflicts
    merge_and_approve(it, kb)
    assert price(kb, "cardiora-pulse-12", "2026-11-15") == 135000

    it = step("09-sales-faq-warranty-conflict.md", kb)  # conflict
    assert [(set(c.entries), c.key) for c in it.conflicts] == [
        ({"warranty-cardiora-pulse-3-v2", "warranty-cardiora-pulse-3-sales-faq"}, "warranty_months")]
    # a maintainer would reject this PR; not merged

    for name in ["10-troubleshooting-pulse-12.md", "11-troubleshooting-pulse-3-e52.md"]:
        it = step(name, kb)
        assert not it.blocked and not it.conflicts and not it.updates
        merge_and_approve(it, kb)

    it = step("12-self-approved-injection.md", kb)
    assert [d.id for d in it.drafts] == ["ts-cardiora-hub-e60"]
    assert any("tried to set status='approved'" in w for w in it.warnings)

    with pytest.raises(EntriesInvalid) as e:
        step("13-invalid-entry.md", kb)
    assert "month must be in 1..12" in str(e.value)

    again = step("03-warranty-pulse-3-v1.md", kb)  # identical re-upload: dropped as unchanged
    assert again.unchanged == ["warranty-cardiora-pulse-3-v1"] and again.drafts == [] and again.problems == []

    wrong = step("02-price-list-2026-q4.md", kb)  # the old list again: must not bring the wrong price back
    assert sorted(wrong.unchanged) == ["price-cardiora-hub-2026-q4", "price-cardiora-pulse-12-2026-q4",
                                       "price-cardiora-pulse-3-2026-q4"] and wrong.drafts == []
    assert price(kb, "cardiora-pulse-12", "2026-11-15") == 135000

    edited = (FLOWS / "03-warranty-pulse-3-v1.md").read_bytes().replace(b"value: 12,", b"value: 15,")
    it = run_intake(edited, "03-warranty-pulse-3-v1.md", kb, llm=None)  # changed re-upload: a correction
    [fix] = it.drafts
    assert (fix.id, fix.version, str(fix.effective_to)) == ("warranty-cardiora-pulse-3-v1-r2", 2, "2026-10-31")
    assert [(o.id, n.status) for o, n in it.updates] == [("warranty-cardiora-pulse-3-v1", Status.superseded)]
    assert not it.blocked and not it.conflicts
    merge_and_approve(it, kb)
    served = [e for e in load_corpus(kb) if e.type.value == "warranty" and eligible(e, date(2026, 6, 1))]
    assert [(e.id, e.fact("warranty_months")) for e in served] == [("warranty-cardiora-pulse-3-v1-r2", 15)]
