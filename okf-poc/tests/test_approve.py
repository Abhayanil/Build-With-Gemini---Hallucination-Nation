import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from okf import Entry, Status, dump_entry, eligible, load_corpus
from okf_tools.approve import ApprovalError, approve
from okf_tools.validate import check

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 6)


def entry(**over):
    e = {"id": "warranty-a", "type": "warranty", "title": "Warranty A", "entity": "dev",
         "status": "approved", "approved_by": "m", "effective_from": "2026-01-01", "owner": "S",
         "source": {"doc": "d.md"}, "facts": [{"key": "warranty_months", "value": 12}]}
    e.update(over)
    return Entry.model_validate(e)


V1 = entry()
V2 = entry(id="warranty-b", status="draft", approved_by=None, effective_from="2026-11-01",
           relations=[{"kind": "supersedes", "target": "warranty-a"}],
           facts=[{"key": "warranty_months", "value": 18}])


def test_approve_stamps_and_end_dates_the_replaced_entry():
    out = {e.id: e for e in approve([V1, V2], {"warranty-b"}, "asha", TODAY)}
    b = out["warranty-b"]
    assert (b.status, b.approved_by, b.approved_on) == (Status.approved, "asha", TODAY)
    assert str(out["warranty-a"].effective_to) == "2026-10-31"
    assert V1.effective_to is None and V2.status == Status.draft  # inputs untouched


def test_merged_but_not_approved_keeps_serving_the_old_entry():
    # the gap the audit measured: a merged replacement draft used to end the live entry
    served = [e.id for e in [V1, V2] if eligible(e, date(2026, 12, 15))]
    assert served == ["warranty-a"]


def test_correction_marks_old_superseded():
    fix = V2.model_copy(update={"effective_from": date(2026, 1, 1)})
    out = {e.id: e for e in approve([V1, fix], {"warranty-b"}, "asha", TODAY)}
    assert out["warranty-a"].status == Status.superseded


@pytest.mark.parametrize("ids,msg", [({"nope"}, "no such entry"), ({"warranty-a"}, "only drafts can be approved")])
def test_refuses_unknown_or_non_draft(ids, msg):
    with pytest.raises(ApprovalError, match=msg):
        approve([V1, V2], ids, "asha", TODAY)


def test_refuses_when_approval_would_leave_a_conflict():
    rival = entry(id="warranty-c", status="draft", approved_by=None, facts=[{"key": "warranty_months", "value": 24}])
    with pytest.raises(ApprovalError, match="conflict on warranty_months"):
        approve([V1, rival], {"warranty-c"}, "asha", TODAY)


def test_refuses_broken_supersedes_link():
    orphan = V2.model_copy(update={"relations": [V2.relations[0].model_copy(update={"target": "gone"})]})
    with pytest.raises(ApprovalError, match="replaces gone, but there is no entry with that id"):
        approve([V1, orphan], {"warranty-b"}, "asha", TODAY)


def test_cli_approves_files_from_a_pr_diff(tmp_path):
    (tmp_path / "a.md").write_text(dump_entry(V1))
    (tmp_path / "b.md").write_text(dump_entry(V2))
    r = subprocess.run([sys.executable, "-m", "okf_tools.approve", str(tmp_path), "--files",
                        str(tmp_path / "b.md"), str(tmp_path / "a.md"), "--by", "asha", "--date", "2026-12-06"],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "approved warranty-b" in r.stdout and "warranty-a: valid until 2026-10-31" in r.stdout
    es = {e.id: e for e in load_corpus(tmp_path)}
    assert es["warranty-b"].approved_on == TODAY and str(es["warranty-a"].effective_to) == "2026-10-31"


def test_cli_reports_refusal_and_writes_nothing(tmp_path):
    (tmp_path / "a.md").write_text(dump_entry(V1))
    r = subprocess.run([sys.executable, "-m", "okf_tools.approve", str(tmp_path), "--ids", "warranty-a", "--by", "x"],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 1 and "Not approved" in r.stdout
    assert (tmp_path / "a.md").read_text() == dump_entry(V1)


def test_validate_flags_entry_superseded_by_a_draft(tmp_path):
    (tmp_path / "a.md").write_text(dump_entry(V1.model_copy(update={"status": Status.superseded})))
    (tmp_path / "b.md").write_text(dump_entry(V2.model_copy(update={"effective_from": date(2026, 1, 1)})))
    _, problems = check(tmp_path)
    assert any("superseded by warranty-b, which is not approved yet" in p for p in problems)


def test_drafts_cannot_carry_approved_on():
    with pytest.raises(ValueError, match="approved_on"):
        Entry.model_validate(V2.model_dump() | {"approved_on": TODAY})
