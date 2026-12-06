from datetime import date

from okf import Entry, eligible


def mk(status="approved", ef="2026-10-01", et="2026-12-31"):
    return Entry.model_validate(dict(
        id="price-x", type="pricing_scheme", title="Price X", entity="vireo-x",
        status=status, approved_by="m" if status == "approved" else None,
        effective_from=ef, effective_to=et, owner="Commercial", source={"doc": "d.md"},
        facts=[{"key": "list_price_inr", "value": 1}]))


def test_window_edges_are_inclusive():
    e = mk()
    assert eligible(e, date(2026, 10, 1)) and eligible(e, date(2026, 12, 31))
    assert not eligible(e, date(2026, 9, 30)) and not eligible(e, date(2027, 1, 1))


def test_open_ended():
    assert eligible(mk(et=None), date(2099, 1, 1))


def test_only_approved_is_served():
    for s in ("draft", "superseded", "deprecated"):
        e = Entry.model_validate({**mk().model_dump(mode="json"), "status": s, "approved_by": None})
        assert not eligible(e, date(2026, 11, 1))
