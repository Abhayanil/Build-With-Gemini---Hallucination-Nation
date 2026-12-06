"""Entitlement is decided from facts and dates only. Each case names the rule it checks."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from voice_agent.workflows.entitlement import Asset, add_months, check_entitlement, check_return
from voice_agent.workflows.facts import load_facts

# The fixed sample knowledge (PulseKit and Vireo): its warranty v1 gives the battery no period
# of its own, which the Cardiora policies never do. The served knowledge is checked below.
FACTS = load_facts(Path(__file__).resolve().parents[1] / "fixtures" / "knowledge")
REPO_FACTS = load_facts(Path(__file__).resolve().parents[2] / "knowledge")
TODAY = date(2026, 12, 6)


def asset(**changes) -> Asset:
    fields = {
        "serial": "P12-000001",
        "model": "pulsekit-p12",
        "clinic_id": "CLN-001",
        "invoice_date": date(2025, 3, 14),
        "delivery_date": date(2025, 3, 17),
        "distance_km": 32,
    }
    return Asset(**{**fields, **changes})


def test_add_months_handles_short_months() -> None:
    assert add_months(date(2025, 3, 14), 12) == date(2026, 3, 14)
    assert add_months(date(2025, 8, 31), 6) == date(2026, 2, 28)
    assert add_months(date(2024, 11, 30), 3) == date(2025, 2, 28)


@pytest.mark.parametrize(
    ("component", "today", "in_warranty", "expires_on"),
    [
        ("device", date(2027, 3, 13), True, date(2027, 3, 14)),  # last covered day
        ("device", date(2027, 3, 14), False, date(2027, 3, 14)),  # first day out
        ("battery", date(2026, 3, 13), True, date(2026, 3, 14)),
        ("battery", TODAY, False, date(2026, 3, 14)),  # battery out, device still in
        ("patient_cable", date(2025, 9, 14), False, date(2025, 9, 14)),
    ],
)
def test_each_component_has_its_own_warranty_period(
    component: str, today: date, in_warranty: bool, expires_on: date
) -> None:
    result = check_entitlement(asset(), FACTS, today=today, component=component)

    assert (result.in_warranty, result.expires_on) == (in_warranty, expires_on)
    assert result.sources[0].cite == "warranty-policy@2.0.0"


@pytest.mark.parametrize(
    ("invoice", "today", "in_warranty", "cited"),
    [
        # Bought the day before the policy changed: 24 months, so still covered.
        (date(2026, 9, 30), date(2027, 11, 1), True, "warranty-vireo-ecg-3-v1@1.0.0"),
        # Bought on the day the new policy started: 12 months, so no longer covered.
        (date(2026, 10, 1), date(2027, 11, 1), False, "warranty-vireo-ecg-3-v2@1.0.0"),
    ],
)
def test_a_customer_keeps_the_warranty_terms_they_bought_under(
    invoice: date, today: date, in_warranty: bool, cited: str
) -> None:
    device = asset(model="vireo-ecg-3", invoice_date=invoice, delivery_date=invoice)

    result = check_entitlement(device, FACTS, today=today)

    assert result.in_warranty is in_warranty
    assert [source.cite for source in result.sources] == [cited]


def test_a_battery_follows_the_device_warranty_when_the_policy_gives_it_no_period() -> None:
    old = asset(model="vireo-ecg-3", invoice_date=date(2026, 9, 1), delivery_date=date(2026, 9, 1))
    new = asset(
        model="vireo-ecg-3", invoice_date=date(2026, 10, 5), delivery_date=date(2026, 10, 5)
    )

    assert check_entitlement(old, FACTS, today=TODAY, component="battery").expires_on == date(
        2028, 9, 1
    )
    # Version 2 gives the battery 6 months of its own.
    assert check_entitlement(new, FACTS, today=TODAY, component="battery").expires_on == date(
        2027, 4, 5
    )


def test_in_warranty_nothing_is_charged() -> None:
    result = check_entitlement(
        asset(invoice_date=date(2026, 6, 10)), FACTS, today=TODAY, component="battery", part="BP-52"
    )

    assert result.in_warranty and result.part_covered and result.labour_covered
    assert result.chargeable_inr == 0 and not result.labour_quote_needed


def test_out_of_warranty_with_no_plan_the_part_is_charged_at_the_listed_price() -> None:
    result = check_entitlement(asset(), FACTS, today=TODAY, component="battery", part="BP-52")

    assert result.chargeable_inr == 2900 and result.labour_quote_needed
    assert [charge.model_dump() for charge in result.charges] == [
        {"label": "part BP-52", "inr": 2900}
    ]
    assert "part BP-52 is chargeable at 2,900 rupees" in result.reasons
    assert "pulsekit-p12-consumables@1.3.0" in [source.cite for source in result.sources]


def test_a_plan_bought_under_2026_terms_covers_parts_except_the_excluded_ones() -> None:
    device = asset(invoice_date=date(2024, 1, 20), plan="plus", plan_start=date(2026, 11, 10))

    battery = check_entitlement(device, FACTS, today=TODAY, component="battery", part="BP-52")
    main = check_entitlement(device, FACTS, today=TODAY)

    # Suraksha Plus: labour and parts, except battery and patient cable.
    assert battery.plan == "Suraksha Plus" and battery.labour_covered
    assert not battery.part_covered and battery.chargeable_inr == 2900
    assert "Suraksha Plus does not cover the battery" in battery.reasons
    assert main.part_covered and main.chargeable_inr == 0 and main.response_hours == 48
    assert "service-plans-2026@3.0.0" in [source.cite for source in main.sources]


def test_a_plan_bought_under_2025_terms_uses_those_terms_and_assumes_nothing() -> None:
    device = asset(invoice_date=date(2024, 1, 20), plan="plus", plan_start=date(2026, 2, 1))

    result = check_entitlement(device, FACTS, today=TODAY, component="battery", part="BP-52")

    # The 2025 entry lists prices only, so its cover is unknown and nothing is free.
    assert "service-plans-2025@2.4.0" in [source.cite for source in result.sources]
    assert not result.part_covered and not result.labour_covered
    assert any("is not on record" in reason for reason in result.reasons)


def test_an_expired_plan_gives_nothing() -> None:
    device = asset(invoice_date=date(2023, 1, 1), plan="premium", plan_start=date(2025, 11, 20))

    result = check_entitlement(device, FACTS, today=TODAY)

    assert result.plan is None and result.response_hours is None


def test_premium_response_is_faster_in_a_metro() -> None:
    plan = {"plan": "premium", "plan_start": date(2026, 11, 15)}

    assert check_entitlement(asset(**plan), FACTS, today=TODAY).response_hours == 48
    assert check_entitlement(asset(**plan, metro=True), FACTS, today=TODAY).response_hours == 24
    basic = asset(plan="basic", plan_start=date(2026, 11, 15))
    assert check_entitlement(basic, FACTS, today=TODAY).response_working_days == 5


def test_travel_beyond_the_free_radius_is_charged_per_kilometre() -> None:
    near = check_entitlement(asset(distance_km=50), FACTS, today=TODAY)
    far = check_entitlement(asset(distance_km=74), FACTS, today=TODAY)

    assert near.chargeable_inr == 0
    assert far.chargeable_inr == 24 * 12  # 24 km beyond 50 km, at Rs 12 per km
    assert far.charges[0].label == "travel, 24 km beyond 50 km"


def test_a_product_with_no_terms_on_record_is_not_assumed_covered() -> None:
    result = check_entitlement(asset(model="vireo-link"), FACTS, today=TODAY)

    assert not result.in_warranty and result.expires_on is None and result.sources == []
    assert "no warranty terms are on record" in result.reasons[0]


def test_dead_on_arrival_is_replaced_within_seven_days_of_delivery() -> None:
    device = asset(delivery_date=date(2026, 12, 1))

    assert check_return(device, FACTS, reason="doa", today=date(2026, 12, 8)).replace_allowed
    late = check_return(device, FACTS, reason="doa", today=date(2026, 12, 9))
    assert not late.replace_allowed and "past the 7-day" in late.reasons[0]
    assert late.sources[0].cite == "return-and-replacement-policy@1.2.0"


def test_a_subsidy_device_is_never_refunded() -> None:
    plain = asset(delivery_date=date(2026, 12, 1))
    subsidised = asset(delivery_date=date(2026, 12, 1), subsidy=True)
    today = date(2026, 12, 6)

    assert check_return(plain, FACTS, reason="unwanted", today=today).refund_allowed
    denied = check_return(subsidised, FACTS, reason="unwanted", today=today)
    assert not denied.refund_allowed
    assert "subsidy devices can be replaced if faulty, not refunded" in denied.reasons
    assert not check_return(
        plain, FACTS, reason="unwanted", today=date(2026, 12, 12)
    ).refund_allowed


def test_a_replacement_is_decided_only_once_the_box_is_known_to_be_kept() -> None:
    device = asset(delivery_date=date(2026, 12, 1))

    def check(**said):
        return check_return(device, FACTS, reason="doa", today=date(2026, 12, 6), **said)

    unknown, kept, lost = check(), check(box_kept=True), check(box_kept=False)

    assert (unknown.decision, unknown.needs) == (None, "box_and_accessories_kept")
    assert (kept.decision, kept.needs, kept.dispatch_working_days) == ("replace", None, 3)
    assert lost.refused and "original box and all accessories must be kept" in lost.reasons[-1]


def test_a_fault_after_the_dead_on_arrival_window_is_a_repair_not_a_replacement() -> None:
    device = asset(delivery_date=date(2026, 11, 1))

    early = check_return(
        asset(delivery_date=date(2026, 12, 1)),
        FACTS,
        reason="faulty",
        today=date(2026, 12, 6),
        box_kept=True,
    )
    late = check_return(device, FACTS, reason="faulty", today=date(2026, 12, 6))

    assert early.decision == "replace"
    assert late.refused and late.reasons[-1] == (
        "a later fault is repaired under warranty, not replaced"
    )


@pytest.mark.parametrize(("sealed", "fee"), [(True, 0), (False, 15)])
def test_the_restocking_fee_applies_only_to_an_opened_device(sealed: bool, fee: int) -> None:
    device = asset(delivery_date=date(2026, 12, 1))

    decision = check_return(
        device, FACTS, reason="unwanted", today=date(2026, 12, 6), sealed=sealed
    )

    assert (decision.decision, decision.restocking_fee_percent) == ("refund", fee)
    assert decision.refund_working_days == 10
    unknown = check_return(device, FACTS, reason="unwanted", today=date(2026, 12, 6))
    assert (unknown.decision, unknown.needs) == (None, "sealed_box")


@pytest.mark.parametrize(
    ("reason", "day", "allowed"),
    [
        ("doa", date(2026, 12, 8), True),  # day 7: the last day
        ("doa", date(2026, 12, 9), False),
        ("unwanted", date(2026, 12, 11), True),  # day 10: the last day
        ("unwanted", date(2026, 12, 12), False),
        ("doa", date(2026, 11, 30), False),  # before the delivery on record
    ],
)
def test_return_windows_are_counted_in_days_from_delivery(
    reason: str, day: date, allowed: bool
) -> None:
    decision = check_return(asset(delivery_date=date(2026, 12, 1)), FACTS, reason=reason, today=day)

    assert decision.refused is not allowed


def test_a_product_with_no_return_terms_on_record_is_refused_not_guessed() -> None:
    decision = check_return(
        asset(model="vireo-ecg-3", delivery_date=date(2026, 12, 1)),
        FACTS,
        reason="doa",
        today=date(2026, 12, 6),
    )

    assert decision.refused and decision.sources == []
    assert decision.reasons == ["no return terms are on record for this product"]


@pytest.mark.parametrize(
    ("invoice", "today", "in_warranty", "cited"),
    [
        # Bought on the last day of policy v1: 12 months, so out of warranty by mid-November 2027.
        (date(2026, 10, 31), date(2027, 11, 15), False, "warranty-cardiora-pulse-3-v1@1.0.0"),
        # Bought on the first day of policy v2: 18 months, so still covered.
        (date(2026, 11, 1), date(2027, 11, 15), True, "warranty-cardiora-pulse-3-v2@1.0.0"),
    ],
)
def test_the_served_cardiora_warranty_follows_the_invoice_date(
    invoice: date, today: date, in_warranty: bool, cited: str
) -> None:
    device = asset(model="cardiora-pulse-3", invoice_date=invoice, delivery_date=invoice)

    result = check_entitlement(device, REPO_FACTS, today=today)

    assert result.in_warranty is in_warranty
    assert [source.cite for source in result.sources] == [cited]
