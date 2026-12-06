"""Contract for okf_tools.bookkeeper. Skipped until the builder implements the module.

  find_conflicts(entries: list[Entry]) -> list[Conflict]
      Conflict has .entries (tuple of 2 ids, any order), .key (fact key)
  apply_supersession(entries: list[Entry]) -> list[Entry]
      returns new Entry objects; does not mutate inputs.
      Rule: for each new entry with a `supersedes` relation to an old entry,
        - if new.effective_from > old.effective_from (time-based):
              old.effective_to = new.effective_from - 1 day (only if unset or later)
        - else (correction): old.status = superseded
"""
from datetime import date

import pytest

bk = pytest.importorskip("okf_tools.bookkeeper")

from build_reference_kb import reference_entries  # noqa: E402
from okf import Entry  # noqa: E402


def approved(**over):
    e = {"id": "warranty-a", "type": "warranty", "title": "Warranty A", "entity": "vireo-ecg-3",
         "status": "approved", "approved_by": "m", "effective_from": "2026-01-01", "owner": "S",
         "source": {"doc": "d.md"}, "facts": [{"key": "warranty_months", "value": 12}]}
    e.update(over)
    return Entry.model_validate(e)


def test_reference_corpus_has_no_conflicts():
    assert bk.find_conflicts(reference_entries()) == []


def test_same_key_overlap_different_value_is_conflict():
    a = approved()
    b = approved(id="warranty-b", facts=[{"key": "warranty_months", "value": 18}])
    cs = bk.find_conflicts([a, b])
    assert len(cs) == 1 and set(cs[0].entries) == {"warranty-a", "warranty-b"} and cs[0].key == "warranty_months"


def test_same_value_is_not_conflict():
    assert bk.find_conflicts([approved(), approved(id="warranty-b")]) == []


def test_disjoint_windows_are_not_conflict():
    a = approved(effective_to="2026-06-30")
    b = approved(id="warranty-b", effective_from="2026-07-01",
                 facts=[{"key": "warranty_months", "value": 6}])
    assert bk.find_conflicts([a, b]) == []


def test_supersedes_link_resolves_overlap_without_conflict():
    a = approved()
    b = approved(id="warranty-b", effective_from="2026-10-01",
                 relations=[{"kind": "supersedes", "target": "warranty-a"}],
                 facts=[{"key": "warranty_months", "value": 6}])
    assert bk.find_conflicts(bk.apply_supersession([a, b])) == []


def test_time_based_supersession_sets_effective_to():
    a = approved()
    b = approved(id="warranty-b", effective_from="2026-10-01",
                 relations=[{"kind": "supersedes", "target": "warranty-a"}],
                 facts=[{"key": "warranty_months", "value": 6}])
    out = {e.id: e for e in bk.apply_supersession([a, b])}
    assert out["warranty-a"].effective_to == date(2026, 9, 30)
    assert out["warranty-a"].status.value == "approved"
    assert a.effective_to is None  # input not mutated


def test_correction_marks_old_superseded():
    a = approved(effective_from="2027-01-01")
    b = approved(id="warranty-b", effective_from="2027-01-01",
                 relations=[{"kind": "supersedes", "target": "warranty-a"}],
                 facts=[{"key": "warranty_months", "value": 9}])
    out = {e.id: e for e in bk.apply_supersession([a, b])}
    assert out["warranty-a"].status.value == "superseded"
