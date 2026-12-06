from pathlib import Path

import pytest

from build_reference_kb import reference_entries
from fakes import FakeLLM, gold_for
from okf import dump_entry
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


def test_reusing_an_existing_id_blocks(kb_with_v1):
    v1 = gold_for("d06-warranty-policy-v1.md")
    it = run_intake((INBOX / "d06-warranty-policy-v1.md").read_bytes(), "d06.md", kb_with_v1, FakeLLM(v1))
    assert it.blocked and "already exists" in it.problems[0]


def test_empty_kb_works(tmp_path):
    it = run_intake((INBOX / "d08-troubleshooting-ecg-3.md").read_bytes(), "d08.md", tmp_path / "none",
                    FakeLLM(gold_for("d08-troubleshooting-ecg-3.md")))
    assert len(it.drafts) == 3 and not it.blocked and it.updates == []
