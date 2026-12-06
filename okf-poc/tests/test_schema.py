from datetime import date

import pytest
from pydantic import ValidationError

from okf import Entry


def base(**over):
    d = dict(id="warranty-x", type="warranty", title="Warranty X", entity="vireo-x",
             effective_from=date(2026, 1, 1), owner="Support", source={"doc": "d.md"},
             facts=[{"key": "warranty_months", "value": 12}])
    d.update(over)
    return d


def test_valid_draft():
    assert Entry.model_validate(base()).status.value == "draft"


def test_approved_requires_approver():
    with pytest.raises(ValidationError, match="approved_by"):
        Entry.model_validate(base(status="approved"))
    Entry.model_validate(base(status="approved", approved_by="maintainer"))


def test_draft_cannot_carry_approver():
    with pytest.raises(ValidationError, match="draft"):
        Entry.model_validate(base(approved_by="x"))


def test_required_facts_per_type():
    with pytest.raises(ValidationError, match="warranty_months"):
        Entry.model_validate(base(facts=[]))
    with pytest.raises(ValidationError, match="fault_code"):
        Entry.model_validate(base(type="troubleshooting", facts=[{"key": "meaning", "value": "x"}]))


def test_pricing_needs_price_or_scheme():
    with pytest.raises(ValidationError, match="list_price_inr"):
        Entry.model_validate(base(type="pricing_scheme", facts=[{"key": "note", "value": "x"}]))


def test_window_order():
    with pytest.raises(ValidationError, match="effective_to"):
        Entry.model_validate(base(effective_to=date(2025, 1, 1)))


def test_no_self_supersede_and_duplicate_facts():
    with pytest.raises(ValidationError, match="itself"):
        Entry.model_validate(base(relations=[{"kind": "supersedes", "target": "warranty-x"}]))
    with pytest.raises(ValidationError, match="duplicate"):
        Entry.model_validate(base(facts=[{"key": "warranty_months", "value": 1},
                                         {"key": "warranty_months", "value": 2}]))


def test_extra_fields_rejected():
    with pytest.raises(ValidationError):
        Entry.model_validate(base(price_guess=1))
