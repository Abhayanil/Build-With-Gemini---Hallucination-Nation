"""The consumables_reorder workflow: items and prices from the knowledge base, never the model."""

from __future__ import annotations

from typing import Any

import pytest
from workflow_rig import Rig, statuses

from voice_agent.workflows.backends import ORDERS, OUTBOX, RESERVATIONS, UNIT_HOLDS
from voice_agent.workflows.facts import FactBook, FactRecord
from voice_agent.workflows.registry import READBACK_MAX_WORDS, SAY_MAX_WORDS
from voice_agent.workflows.reorder import MAX_QTY_PER_LINE
from voice_agent.workflows.roles import DEMO_APPROVER, FIELD_ENGINEER_ORDER_LIMIT_INR

# 4 packs of electrodes at 450 and 10 paper rolls at 120: 3,000 rupees.
ITEMS = [{"part_number": "EL-50", "qty": 4}, {"part_number": "TP-80", "qty": 10}]
ORDER = {"clinic_id": "CLN-001", "items": ITEMS}


@pytest.fixture
def rig() -> Rig:
    return Rig()


def propose(rig: Rig, slots: dict[str, Any], **more: Any) -> dict[str, Any]:
    return rig.engine.propose("consumables_reorder", slots, session_id="s1", **more)


# -- slots ------------------------------------------------------------------------


def test_it_asks_for_the_clinic_and_the_items_and_writes_nothing(rig: Rig) -> None:
    view = propose(rig, {})

    assert view["status"] == "collecting"
    assert [slot["name"] for slot in view["missing_slots"]] == ["clinic_id", "items"]
    assert rig.count(ORDERS) == rig.count(OUTBOX) == 0


@pytest.mark.parametrize(
    "who", [{"clinic_id": "cln 001"}, {"clinic_id": "sharma clinic"}, {"serial": "P12 4839 01"}]
)
def test_the_clinic_is_found_by_id_by_name_or_by_one_of_its_devices(
    rig: Rig, who: dict[str, str]
) -> None:
    view = propose(rig, {**who, "items": ITEMS})

    assert view["status"] == "awaiting_confirmation"
    assert view["readback"].startswith("For Sharma Clinic: I will order")
    assert view["card"]["fields"][1] == {
        "label": "Deliver to",
        "value": "Demo Street 1, Hubli (invented)",
    }


def test_an_unknown_clinic_or_a_misheard_serial_is_sent_back_with_candidates(rig: Rig) -> None:
    by_name = propose(rig, {"clinic_id": "Sharme Clinik", "items": ITEMS})
    by_serial = propose(rig, {"serial": "P12 4839 07", "items": ITEMS})

    assert by_name["invalid_slots"][0]["say_as"][0] == "Sharma Clinic"
    assert by_serial["invalid_slots"][0]["candidates"][0] == "P12-483901"
    assert by_name["status"] == by_serial["status"] == "collecting"


@pytest.mark.parametrize(
    ("items", "heard"),
    [
        ([{"part_number": "EL-55", "qty": 1}], "EL-55"),
        ([{"part_number": "EL-50", "qty": 0}], "0 of EL-50"),
        ([{"part_number": "EL-50", "qty": -2}], "-2 of EL-50"),
        ([{"part_number": "EL-50", "qty": "a few"}], "a few of EL-50"),
        ([{"part_number": "EL-50", "qty": 2.5}], "2.5 of EL-50"),
        ([{"part_number": "EL-50", "qty": MAX_QTY_PER_LINE + 1}], "51 of EL-50"),
        ([{"part_number": "EL-50"}], "None of EL-50"),
        ("four packs of electrodes", "four packs of electrodes"),
    ],
)
def test_an_unknown_part_or_a_bad_quantity_is_refused_not_guessed(
    rig: Rig, items: Any, heard: str
) -> None:
    view = propose(rig, {"clinic_id": "CLN-001", "items": items})

    assert view["status"] == "collecting"
    (bad,) = view["invalid_slots"]
    assert (bad["name"], bad["heard"]) == ("items", heard)
    assert "items" not in rig.engine.get(view["plan_id"])["slots"]


def test_a_misheard_part_number_comes_back_with_the_closest_parts(rig: Rig) -> None:
    view = propose(rig, {"clinic_id": "CLN-001", "items": [{"part_number": "TP 8", "qty": 2}]})

    assert view["invalid_slots"][0]["candidates"][0] == "TP-80"
    assert view["invalid_slots"][0]["say_as"][0] == "TP, 8 0"


def test_lines_for_the_same_part_are_added_and_heard_forms_are_normalised(rig: Rig) -> None:
    items = [
        {"part_number": "tp 80", "qty": 4},
        {"part_number": "TP-80", "quantity": "6"},
        {"part": "el50", "qty": 4.0},
    ]

    view = propose(rig, {"clinic_id": "CLN-001", "items": items})

    assert rig.engine.get(view["plan_id"])["slots"]["items"] == ITEMS
    assert view["hash"] == rig.ready("consumables_reorder", ORDER, session="s2")["hash"]


def test_a_new_list_of_items_replaces_the_old_one_and_changes_the_hash(rig: Rig) -> None:
    first = rig.ready("consumables_reorder", ORDER)

    second = propose(rig, {"items": [{"part_number": "EL-50", "qty": 2}]}, plan_id=first["plan_id"])

    assert second["plan_id"] == first["plan_id"] and second["hash"] != first["hash"]
    assert "2 EL-50" in second["readback"] and "TP-80" not in second["readback"]
    assert second["card"]["chargeable_inr"] == 900


# -- prices come from facts -----------------------------------------------------------


def test_prices_and_the_total_come_from_the_consumables_entry(rig: Rig) -> None:
    view = rig.ready("consumables_reorder", ORDER)

    card = view["card"]
    assert [(line["part"], line["unit_inr"], line["line_inr"]) for line in card["lines"]] == [
        ("EL-50", 450, 1800),
        ("TP-80", 120, 1200),
    ]
    assert card["chargeable_inr"] == 3000 and card["total_excludes"] == ["delivery", "taxes"]
    assert card["lines"][0]["say_as"] == "EL, 5 0" and card["lines"][0]["stock"] == "in stock"
    assert [(s["entry_id"], s["version"]) for s in view["sources"]] == [
        ("pulsekit-p12-consumables", "1.3.0")
    ]
    assert view["steps"][2]["chargeable"] is True


def test_the_model_cannot_set_a_price_or_a_total(rig: Rig) -> None:
    sneaky = {
        "clinic_id": "CLN-001",
        "items": [{"part_number": "EL-50", "qty": 4, "unit_inr": 1, "price": 1, "line_inr": 4}],
        "_total_inr": 4,
        "total_inr": 4,
        "_lines": [],
    }

    view = propose(rig, sneaky)

    assert view["card"]["chargeable_inr"] == 1800
    assert rig.engine.get(view["plan_id"])["slots"]["items"] == [{"part_number": "EL-50", "qty": 4}]


def test_the_readback_gives_the_total_and_says_delivery_and_taxes_are_to_be_quoted(
    rig: Rig,
) -> None:
    view = rig.ready("consumables_reorder", ORDER)

    assert view["readback"] == (
        "For Sharma Clinic: I will order 4 EL-50 pack of 50 electrodes and 10 TP-80 printer "
        "paper roll, total 3,000 rupees; delivery and taxes are to be quoted, and message "
        "the clinic."
    )
    assert {"label": "Delivery and taxes", "value": "To be quoted"} in view["card"]["fields"]


def test_a_long_order_still_gets_a_short_readback_with_every_item_and_the_total(rig: Rig) -> None:
    parts = ["BP-52", "CC-01", "DA-18M", "EL-50", "ES-06", "PC-10", "TP-80"]
    items = [{"part_number": part, "qty": 1} for part in parts]

    view = rig.ready("consumables_reorder", {"clinic_id": "CLN-002", "items": items})

    assert len(view["readback"].split()) <= READBACK_MAX_WORDS
    assert all(f"1 {part}" in view["readback"] for part in parts)
    assert "total 10,970 rupees" in view["readback"]


def test_an_address_the_user_gives_is_read_back_and_used(rig: Rig) -> None:
    view = rig.ready("consumables_reorder", {**ORDER, "delivery_address": "Ward 3 store room"})

    assert "delivered to Ward 3 store room" in view["readback"]
    rig.engine.execute(view["plan_id"], confirmation="yes")
    assert rig.store.get(ORDERS, "ORD-0001")["delivery_address"] == "Ward 3 store room"


def test_a_clinic_with_no_address_on_record_is_asked_for_one(rig: Rig) -> None:
    rig.engine.ops.clinics()  # seed, then blank the address
    clinic = rig.store.get("clinics", "CLN-001")
    rig.store.put("clinics", "CLN-001", {**clinic, "address": ""})

    view = propose(rig, ORDER)

    assert [slot["name"] for slot in view["missing_slots"]] == ["delivery_address"]


# -- execution ----------------------------------------------------------------------


def test_the_happy_path_places_one_order_and_allocates_its_stock(rig: Rig) -> None:
    outcome = rig.run("consumables_reorder", ORDER)

    assert outcome["status"] == "done"
    assert [(r["step"], r.get("ref")) for r in outcome["results"]] == [
        ("price_lookup", None),
        ("check_stock", None),
        ("create_order", "ORD-0001"),
        ("notify_clinic", "NTF-0001"),
    ]
    order = rig.store.get(ORDERS, "ORD-0001")
    assert (order["clinic_id"], order["total_inr"], order["status"]) == ("CLN-001", 3000, "placed")
    assert [(line["part"], line["status"], line["depot"]) for line in order["lines"]] == [
        ("EL-50", "allocated", "hubli"),
        ("TP-80", "allocated", "hubli"),
    ]
    assert rig.count(UNIT_HOLDS) == 14  # 4 packs and 10 rolls, one hold each
    assert all("expires_at" not in r for _, r in rig.store.list(RESERVATIONS))  # allocations
    message = rig.store.get(OUTBOX, "NTF-0001")
    assert message["template"] == "order_placed" and message["payload"]["total_inr"] == 3000
    assert outcome["say"] == (
        "Order ORD-0001 is placed for Sharma Clinic, total 3,000 rupees before delivery and "
        "taxes. The clinic has been messaged."
    )
    assert rig.engine.status("ORD-0001")["summary"].startswith("Sharma Clinic: total 3,000")


def test_executing_twice_places_one_order(rig: Rig) -> None:
    view = rig.ready("consumables_reorder", ORDER)

    first = rig.engine.execute(view["plan_id"], confirmation="yes")
    second = rig.engine.execute(view["plan_id"], confirmation="yes")

    assert second == first and rig.count(ORDERS) == rig.count(OUTBOX) == 1
    assert rig.count(UNIT_HOLDS) == 14


def test_the_audit_log_cites_the_price_list_used(rig: Rig) -> None:
    view = rig.ready("consumables_reorder", ORDER)
    rig.engine.execute(view["plan_id"], confirmation="yes")

    events = rig.engine.audit.events(view["plan_id"])

    priced = next(e for e in events if e["event"] == "step_done" and e["step"] == "price_lookup")
    assert priced["kb_sources"] == ["pulsekit-p12-consumables@1.3.0"] == events[0]["kb_sources"]
    assert rig.engine.audit.verify(view["plan_id"])


def test_a_line_no_depot_can_supply_goes_on_backorder_and_the_user_is_told_first(
    rig: Rig,
) -> None:
    items = [{"part_number": "CC-01", "qty": 3}, {"part_number": "EL-50", "qty": 1}]
    view = rig.ready("consumables_reorder", {"clinic_id": "CLN-001", "items": items})
    assert "CC-01 is short and will be backordered." in view["readback"]
    assert view["card"]["lines"][0]["stock"] == "backorder likely"

    outcome = rig.engine.execute(view["plan_id"], confirmation="yes")

    assert outcome["status"] == "partial" and statuses(outcome)["create_order"] == "done"
    lines = rig.store.get(ORDERS, "ORD-0001")["lines"]
    assert [(line["part"], line["status"]) for line in lines] == [
        ("CC-01", "backorder"),
        ("EL-50", "allocated"),
    ]
    assert rig.count(UNIT_HOLDS) == 1  # no carry case was half-taken from the depot with two
    assert "CC-01 is on backorder." in outcome["say"]
    assert len(outcome["say"].split()) <= SAY_MAX_WORDS


def test_stock_comes_from_the_next_depot_when_the_near_one_is_short(rig: Rig) -> None:
    items = [{"part_number": "EL-50", "qty": 20}]  # hubli holds 12, blr 40

    rig.run("consumables_reorder", {"clinic_id": "CLN-001", "items": items})

    assert rig.store.get(ORDERS, "ORD-0001")["lines"][0]["depot"] == "blr"


def test_a_failed_critical_step_cancels_the_order_and_frees_its_stock(rig: Rig) -> None:
    def no_gateway(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("sms gateway down")

    rig.engine.ops.queue_message = no_gateway  # type: ignore[method-assign]

    outcome = rig.run("consumables_reorder", ORDER)

    assert outcome["status"] == "failed"
    assert statuses(outcome) == {
        "price_lookup": "done",
        "check_stock": "done",
        "create_order": "compensated",
        "notify_clinic": "failed",
    }
    assert rig.store.get(ORDERS, "ORD-0001")["status"] == "cancelled"  # kept, not deleted
    assert rig.count(UNIT_HOLDS) == 0
    assert {r["status"] for _, r in rig.store.list(RESERVATIONS)} == {"released"}
    assert "Nothing was ordered" in outcome["say"] and "gateway" not in outcome["say"]


def test_a_price_that_changed_after_the_readback_orders_nothing(rig: Rig) -> None:
    view = rig.ready("consumables_reorder", ORDER)
    old = rig.engine._deps.facts
    dearer = [
        FactRecord(
            **{
                **record.model_dump(),
                "version": "1.4.0",
                "facts": {**record.facts, "price_inr_EL-50": 475},
            }
        )
        if record.entry_id == "pulsekit-p12-consumables"
        else record
        for record in old.records
    ]
    rig.engine._deps.facts = FactBook(dearer)

    outcome = rig.engine.execute(view["plan_id"], confirmation="yes")

    assert outcome["status"] == "failed" and statuses(outcome)["price_lookup"] == "failed"
    assert rig.count(ORDERS) == rig.count(OUTBOX) == rig.count(UNIT_HOLDS) == 0
    assert "a price has changed since the read-back" in outcome["say"]
    # Proposing again prices it afresh, with the new version cited.
    again = rig.ready("consumables_reorder", ORDER, session="s2")
    assert again["card"]["chargeable_inr"] == 3100 and again["sources"][0]["version"] == "1.4.0"


# -- sign-off ----------------------------------------------------------------------


def test_a_field_engineers_order_above_the_limit_waits_for_a_supervisor(rig: Rig) -> None:
    items = [{"part_number": "BP-52", "qty": 5}, {"part_number": "ES-06", "qty": 4}]  # 21,700
    view = rig.ready("consumables_reorder", {"clinic_id": "CLN-002", "items": items})
    assert view["card"]["chargeable_inr"] > FIELD_ENGINEER_ORDER_LIMIT_INR
    assert view["approval"]["reason"].startswith("an order above 20,000 rupees")
    assert view["readback"].endswith("This needs supervisor approval first.")
    assert len(view["readback"].split()) <= READBACK_MAX_WORDS

    waiting = rig.engine.execute(view["plan_id"], confirmation="yes")
    assert waiting["status"] == "pending_approval" and rig.count(ORDERS) == 0

    done = rig.engine.approve(view["plan_id"], approver=DEMO_APPROVER)
    assert done["status"] == "done" and rig.store.get(ORDERS, "ORD-0001")["total_inr"] == 21700


def test_an_order_at_the_limit_or_by_another_role_needs_no_approval() -> None:
    at_limit = [{"part_number": "PC-10", "qty": 6}, {"part_number": "TP-80", "qty": 6}]
    over = [{"part_number": "BP-52", "qty": 5}, {"part_number": "ES-06", "qty": 4}]

    engineer = Rig().ready("consumables_reorder", {"clinic_id": "CLN-002", "items": at_limit})
    agent = Rig(actor=_actor("support_agent")).ready(
        "consumables_reorder", {"clinic_id": "CLN-002", "items": over}
    )

    assert engineer["card"]["chargeable_inr"] == 19920 and "approval" not in engineer
    assert agent["card"]["chargeable_inr"] == 21700 and "approval" not in agent


def _actor(role: str) -> Any:
    from voice_agent.workflows.roles import Actor

    return Actor(id="someone", role=role)
