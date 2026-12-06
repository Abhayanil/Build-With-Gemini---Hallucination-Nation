import tempfile
from pathlib import Path

import pytest

from build_reference_kb import reference_entries
from fakes import FakeLLM, gold_for
from okf import Status, dump_entry
from okf_tools.intake import pr_body, run_intake

INBOX = Path(__file__).resolve().parents[1] / "inbox" / "dev"


@pytest.fixture
def kb_with_v1(tmp_path):
    """A kb holding only the approved v1 warranty, open-ended (before v2 arrives)."""
    v1 = next(e for e in reference_entries() if e.id == "warranty-vireo-ecg-3-v1")
    v1 = v1.model_copy(update={"effective_to": None})
    (tmp_path / "warranty").mkdir()
    (tmp_path / "warranty" / f"{v1.id}.md").write_text(dump_entry(v1))
    return tmp_path


def test_replacement_closes_old_entry(kb_with_v1):
    it = run_intake((INBOX / "d07-warranty-policy-v2.md").read_bytes(), "d07 warranty v2.md", kb_with_v1,
                    FakeLLM(gold_for("d07-warranty-policy-v2.md")))
    assert not it.blocked and it.conflicts == []
    [(old, new)] = it.updates
    assert old.effective_to is None and str(new.effective_to) == "2026-09-30"
    # the PR holds only the source and the draft; v1 is end-dated when the draft is approved
    assert set(it.files) == {"inbox/submitted/d07-warranty-v2.md", "kb/warranty/warranty-vireo-ecg-3-v2.md"}
    body = pr_body(it, "Asha")
    assert "submitted by Asha" in body and "effective_to: `None` -> `2026-09-30`" in body
    assert "No conflicts." in body


def test_missing_supersedes_link_is_a_conflict(kb_with_v1):
    v2 = gold_for("d07-warranty-policy-v2.md")
    v2[0]["relations"] = []
    it = run_intake(b"Warranty 12 months. Battery 6 months.", "v2.md", kb_with_v1, FakeLLM(v2))
    assert [(set(c.entries), c.key) for c in it.conflicts] == \
        [({"warranty-vireo-ecg-3-v1", "warranty-vireo-ecg-3-v2"}, "warranty_months")]
    assert "A human must decide" in pr_body(it)




def _reference_kb() -> Path:
    """The reference (Vireo) KB, written to a scratch folder.

    kb/ holds the live knowledge the voice agent serves (Cardiora Health since 2026-12-06),
    so tests that need the reference entries build their own copy.
    """
    kb = Path(tempfile.mkdtemp(prefix="okf-reference-kb-"))
    for e in reference_entries():
        (kb / e.type.value).mkdir(exist_ok=True)
        (kb / e.type.value / f"{e.id}.md").write_text(dump_entry(e))
    return kb


KB = _reference_kb()
V1 = """---
id: warranty-vireo-ecg-3-v1
type: warranty
title: Vireo ECG-3 warranty policy v1
entity: vireo-ecg-3
effective_from: 2025-01-01
owner: Customer Support Operations
facts:
  - {key: warranty_months, value: %d, unit: months}
---
Standard warranty from the date of purchase.
"""


def write(kb, *entries):
    for e in entries:
        p = kb / e.type.value / f"{e.id}.md"
        p.parent.mkdir(exist_ok=True)
        p.write_text(dump_entry(e))


def approve(entry):
    return entry.model_copy(update={"status": Status.approved, "approved_by": "maintainer"})


def test_identical_reupload_is_dropped_as_unchanged(kb_with_v1):
    v1 = gold_for("d06-warranty-policy-v1.md")
    it = run_intake((INBOX / "d06-warranty-policy-v1.md").read_bytes(), "d06.md", kb_with_v1, FakeLLM(v1))
    assert it.unchanged == ["warranty-vireo-ecg-3-v1"] and it.drafts == [] and it.updates == []
    assert it.problems == [] and it.files == {}
    assert it.empty and it.blocked  # nothing to open a pull request for
    text = "\n".join(it.warnings)
    assert "left out as unchanged" in text and "Nothing to change" in text
    assert "## Unchanged (left out)" in pr_body(it)


def test_changed_reupload_becomes_a_revision_that_supersedes(kb_with_v1):
    v1 = gold_for("d06-warranty-policy-v1.md")
    v1[0]["facts"][0]["value"] = 18
    it = run_intake(b"Warranty: 18 months.", "d06.md", kb_with_v1, FakeLLM(v1))
    [new] = it.drafts
    assert (new.id, new.version, new.status.value) == ("warranty-vireo-ecg-3-v1-r2", 2, "draft")
    assert [(r.kind.value, r.target) for r in new.relations] == [("supersedes", "warranty-vireo-ecg-3-v1")]
    [(old, after)] = it.updates
    assert old.status.value == "approved" and after.status.value == "superseded"  # same start date: a correction
    assert not it.blocked and it.conflicts == [] and it.unchanged == []
    assert it.revisions == {"warranty-vireo-ecg-3-v1-r2": "warranty-vireo-ecg-3-v1"}
    # the old entry is rewritten by the approval step, not by this PR
    assert set(it.files) == {"inbox/submitted/d06.md", "kb/warranty/warranty-vireo-ecg-3-v1-r2.md"}
    assert it.touches == ["kb/warranty/warranty-vireo-ecg-3-v1.md"]
    assert any("changes it (warranty_months). Saved as warranty-vireo-ecg-3-v1-r2 (version 2)" in w
               for w in it.warnings)
    assert "Corrects `warranty-vireo-ecg-3-v1` (version 2)" in pr_body(it)
    assert load_entry_text(it.files["kb/warranty/warranty-vireo-ecg-3-v1-r2.md"]).version == 2


def load_entry_text(content: bytes):
    from okf import Entry
    from okf.loader import parse_text
    data, body = parse_text(content.decode())
    return Entry.model_validate({**data, "body": body})


def test_second_correction_builds_on_the_first(kb_with_v1):
    first = run_intake((V1 % 18).encode(), "v1.md", kb_with_v1, None)
    [r2] = first.drafts
    [(_, old)] = first.updates
    write(kb_with_v1, approve(r2), old)

    again = run_intake((V1 % 18).encode(), "v1.md", kb_with_v1, None)  # same as the current revision
    assert again.unchanged == ["warranty-vireo-ecg-3-v1"] and again.drafts == []
    assert any("the same as the current entry warranty-vireo-ecg-3-v1-r2" in w for w in again.warnings)

    third = run_intake((V1 % 20).encode(), "v1.md", kb_with_v1, None)
    [r3] = third.drafts
    assert (r3.id, r3.version) == ("warranty-vireo-ecg-3-v1-r3", 3)
    assert [r.target for r in r3.relations] == ["warranty-vireo-ecg-3-v1-r2"]
    assert [(o.id, n.status.value) for o, n in third.updates] == [("warranty-vireo-ecg-3-v1-r2", "superseded")]
    assert not third.blocked and third.conflicts == []


def test_an_old_version_uploaded_again_does_not_undo_its_correction(kb_with_v1):
    first = run_intake((V1 % 18).encode(), "v1.md", kb_with_v1, None)
    write(kb_with_v1, approve(first.drafts[0]), first.updates[0][1])
    v1 = gold_for("d06-warranty-policy-v1.md")  # the original 24 months, through Gemini
    it = run_intake(b"Warranty: 24 months.", "d06.md", kb_with_v1, FakeLLM(v1))
    assert it.drafts == [] and it.unchanged == ["warranty-vireo-ecg-3-v1"]
    assert any("earlier version warranty-vireo-ecg-3-v1, which warranty-vireo-ecg-3-v1-r2 has since corrected" in w
               for w in it.warnings)


def test_ready_made_entries_compare_wording_but_gemini_drafts_do_not(kb_with_v1):
    v1 = gold_for("d06-warranty-policy-v1.md")
    v1[0]["title"], v1[0]["body"] = "ECG-3 warranty, first policy", "Reworded by the model."
    it = run_intake(b"Warranty: 24 months.", "d06.md", kb_with_v1, FakeLLM(v1))
    assert it.unchanged == ["warranty-vireo-ecg-3-v1"]  # same facts and dates: wording alone is not a change
    it = run_intake((V1 % 24).encode(), "v1.md", kb_with_v1, None)  # a person edited the text
    assert [d.id for d in it.drafts] == ["warranty-vireo-ecg-3-v1-r2"]
    assert any("(body)" in w for w in it.warnings)


def test_seeded_kb_reuploads_of_d05_d07_d09_are_unchanged():
    """Issue #19: with kb/ seeded these documents are no longer blocked; they are already in."""
    for name, n in [("d05-price-list-2027-q1.md", 3), ("d07-warranty-policy-v2.md", 1),
                    ("d09-clinic-starter-scheme.md", 1)]:
        it = run_intake((INBOX / name).read_bytes(), name, KB, FakeLLM(gold_for(name)))
        assert len(it.unchanged) == n and it.drafts == [] and it.problems == [], (name, it.problems)


def test_corrected_entry_keeps_the_end_date_a_later_entry_gave_it():
    """v1 was end-dated when v2 replaced it; a correction to v1 must not run into v2."""
    v1 = gold_for("d06-warranty-policy-v1.md")
    v1[0]["facts"][0]["value"] = 18
    it = run_intake(b"Warranty: 18 months.", "d06.md", KB, FakeLLM(v1))
    [new] = it.drafts
    assert new.id == "warranty-vireo-ecg-3-v1-r2" and str(new.effective_to) == "2026-09-30"
    assert it.conflicts == [] and not it.blocked
    assert [(o.id, n.status.value) for o, n in it.updates] == [("warranty-vireo-ecg-3-v1", "superseded")]


def test_unknown_applies_to_is_a_warning(tmp_path):
    name = "d09-clinic-starter-scheme.md"
    it = run_intake((INBOX / name).read_bytes(), name, tmp_path / "none", FakeLLM(gold_for(name)))
    assert not it.blocked and it.problems == [] and len(it.drafts) == 1
    assert sum("which is not in the knowledge base yet" in w for w in it.warnings) == 2
    assert "## Reviewer checks" in pr_body(it)


def test_unknown_supersedes_blocks_in_plain_words(tmp_path):
    name = "d07-warranty-policy-v2.md"
    it = run_intake((INBOX / name).read_bytes(), name, tmp_path / "none", FakeLLM(gold_for(name)))
    assert it.blocked and it.problems == [
        "warranty-vireo-ecg-3-v2 says it replaces warranty-vireo-ecg-3-v1, but there is no entry with that id. "
        "Correct the id, or add that entry first."]


def test_empty_kb_works(tmp_path):
    it = run_intake((INBOX / "d08-troubleshooting-ecg-3.md").read_bytes(), "d08.md", tmp_path / "none",
                    FakeLLM(gold_for("d08-troubleshooting-ecg-3.md")))
    assert len(it.drafts) == 3 and not it.blocked and it.updates == []
