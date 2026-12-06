"""The plan engine: propose, confirm-then-execute, idempotency, compensation, audit."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from voice_agent.contracts import TicketCreate
from voice_agent.ticketing import SqliteTicketStore
from voice_agent.workflows.backends import OUTBOX, RESERVATIONS, SLOT_CLAIMS, UNIT_HOLDS, VISITS
from voice_agent.workflows.docstore import SqliteDocStore
from voice_agent.workflows.engine import OPERATIONS, PlanEngine, step_key
from voice_agent.workflows.facts import load_facts

KNOWLEDGE = Path(__file__).resolve().parents[2] / "knowledge"
NOON = datetime(2026, 12, 6, 6, 30, tzinfo=UTC)  # Sunday 6 December 2026, midday in India

# Out of battery warranty, plan cover unknown (2025 terms): chargeable, so consent is needed.
VISIT = {
    "serial": "P12 4839 01",
    "fault_code": "e204",
    "symptom": "battery overheating",
    "customer_consent": True,
}
# In warranty: nothing to pay.
FREE_VISIT = {"serial": "P12-483915", "fault_code": "E-204", "symptom": "battery overheating"}
# A clinic in a region with no engineer on the roster.
NO_ENGINEER = {"serial": "P12-610233", "symptom": "screen is blank", "customer_consent": True}


class Rig:
    def __init__(self, tickets: SqliteTicketStore | None = None) -> None:
        self.tickets = tickets or SqliteTicketStore()
        self.store = SqliteDocStore()
        self.waits: list[float] = []
        self.engine = PlanEngine(
            self.tickets,
            self.store,
            load_facts(KNOWLEDGE),
            clock=lambda: NOON,
            sleep=self.waits.append,
        )

    def ready(self, slots: dict[str, Any] = VISIT, session: str = "s1") -> dict[str, Any]:
        view = self.engine.propose("fault_to_visit", slots, session_id=session)
        assert view["status"] == "awaiting_confirmation", view
        return view

    def run(self, slots: dict[str, Any] = VISIT) -> dict[str, Any]:
        return self.engine.execute(self.ready(slots)["plan_id"], confirmation="yes, go ahead")

    def count(self, collection: str) -> int:
        return len(self.store.list(collection))


@pytest.fixture
def rig() -> Rig:
    return Rig()


def statuses(outcome: dict[str, Any]) -> dict[str, str]:
    return {result["step"]: result["status"] for result in outcome["results"]}


# -- propose -----------------------------------------------------------------


def test_propose_asks_for_one_missing_slot_at_a_time_and_writes_nothing(rig: Rig) -> None:
    view = rig.engine.propose("fault_to_visit", {"fault_code": "E-204"}, session_id="s1")

    assert view["status"] == "collecting" and "readback" not in view
    assert [slot["name"] for slot in view["missing_slots"]] == ["serial", "symptom"]
    assert view["missing_slots"][0]["repeat_style"] == "digits_grouped"
    assert rig.tickets.list_tickets() == [] and rig.tickets.list_faults() == []
    assert rig.engine.audit.events(view["plan_id"]) == []  # nothing to audit until it is a plan


def test_slots_from_later_calls_are_merged_into_the_same_plan(rig: Rig) -> None:
    first = rig.engine.propose("fault_to_visit", {"symptom": "battery hot"}, session_id="s1")
    second = rig.engine.propose(
        "fault_to_visit", {"serial": "P12-483915"}, session_id="s1", plan_id=first["plan_id"]
    )

    assert second["plan_id"] == first["plan_id"] and second["status"] == "awaiting_confirmation"
    assert rig.engine.get(first["plan_id"])["slots"]["symptom"] == "battery hot"


def test_a_misheard_serial_is_refused_with_candidates_to_read_back(rig: Rig) -> None:
    view = rig.engine.propose(
        "fault_to_visit", {"serial": "P12 4839 07", "symptom": "x"}, session_id="s1"
    )

    assert view["status"] == "collecting"
    (bad,) = view["invalid_slots"]
    assert (bad["name"], bad["heard"]) == ("serial", "P12 4839 07")
    assert bad["candidates"][0] == "P12-483901" and bad["say_as"][0] == "P12, 48, 39, 01"
    assert "serial" not in rig.engine.get(view["plan_id"])["slots"]  # never kept as heard


def test_an_unknown_fault_code_part_or_window_is_refused(rig: Rig) -> None:
    slots = {**FREE_VISIT, "fault_code": "E-999", "part": "XX-1", "preferred_window": "soonish"}

    view = rig.engine.propose("fault_to_visit", slots, session_id="s1")

    assert [bad["name"] for bad in view["invalid_slots"]] == [
        "fault_code",
        "part",
        "preferred_window",
    ]


def test_a_chargeable_visit_needs_the_customers_consent_first(rig: Rig) -> None:
    slots = {key: value for key, value in VISIT.items() if key != "customer_consent"}

    view = rig.engine.propose("fault_to_visit", slots, session_id="s1")

    assert view["status"] == "collecting"
    (ask,) = view["missing_slots"]
    assert ask["name"] == "customer_consent" and "2,900 rupees" in ask["ask"]
    assert view["entitlement"]["chargeable_inr"] == 2900
    agreed = rig.engine.propose(
        "fault_to_visit", {"customer_consent": True}, session_id="s1", plan_id=view["plan_id"]
    )
    assert agreed["status"] == "awaiting_confirmation"


def test_a_ready_plan_has_steps_a_short_readback_and_its_sources(rig: Rig) -> None:
    view = rig.ready()

    assert [step["name"] for step in view["steps"]] == [
        "log_fault",
        "check_entitlement",
        "create_ticket",
        "reserve_part",
        "book_visit",
        "notify_clinic",
    ]
    assert view["steps"][3] == {
        "name": "reserve_part",
        "summary": "reserve battery pack BP-52",
        "chargeable": True,
    }
    readback = view["readback"]
    assert len(readback.split()) <= 45
    assert "P12, 48, 39, 01" in readback and "2,900 rupees" in readback
    assert "Monday 7 December morning, 10 to 12" in readback  # Sunday has no visits
    cited = {f"{s['entry_id']}@{s['version']}" for s in view["sources"]}
    assert {"warranty-policy@2.0.0", "fault-e-204-battery-temperature@1.0.1"} <= cited
    assert view["card"]["fields"][0]["say_as"] == "P12, 48, 39, 01"


def test_a_visit_in_warranty_is_free_and_needs_no_consent(rig: Rig) -> None:
    view = rig.ready(FREE_VISIT)

    assert view["entitlement"]["in_warranty"] is True
    assert "There is no charge." in view["readback"]
    assert not any(step["chargeable"] for step in view["steps"])


def test_changing_a_slot_changes_the_hash_and_the_same_slots_do_not(rig: Rig) -> None:
    first = rig.ready(FREE_VISIT)
    same = rig.engine.propose("fault_to_visit", {}, session_id="s1", plan_id=first["plan_id"])
    changed = rig.engine.propose(
        "fault_to_visit",
        {"preferred_window": "afternoon"},
        session_id="s1",
        plan_id=first["plan_id"],
    )

    assert same["hash"] == first["hash"] and changed["hash"] != first["hash"]
    assert "afternoon, 2 to 4" in changed["readback"]
    proposed = [e for e in rig.engine.audit.events(first["plan_id"]) if e["event"] == "proposed"]
    assert len(proposed) == 2  # one per version of the plan, not one per call


def test_a_plan_belongs_to_the_session_that_started_it(rig: Rig) -> None:
    mine = rig.ready(FREE_VISIT)

    theirs = rig.engine.propose(
        "fault_to_visit", {"symptom": "hijack"}, session_id="other", plan_id=mine["plan_id"]
    )

    assert theirs["plan_id"] != mine["plan_id"]
    assert rig.engine.get(mine["plan_id"])["slots"]["symptom"] == "battery overheating"
    with pytest.raises(LookupError):
        rig.engine.cancel(mine["plan_id"], session_id="other")


# -- execute -----------------------------------------------------------------


def test_the_happy_path_makes_one_record_per_step(rig: Rig) -> None:
    outcome = rig.run()

    assert outcome["status"] == "done"
    assert [(r["step"], r.get("ref")) for r in outcome["results"]] == [
        ("log_fault", "FLT-0001"),
        ("check_entitlement", None),
        ("create_ticket", "TKT-0001"),
        ("reserve_part", "RSV-0001"),
        ("book_visit", "VIS-0001"),
        ("notify_clinic", "NTF-0001"),
    ]
    ticket = rig.tickets.get_ticket("TKT-0001")
    assert (ticket.priority.value, ticket.customer, ticket.asset_serial) == (
        "high",
        "Sharma Clinic",
        "P12-483901",
    )
    assert (ticket.fault_id, ticket.plan_id, ticket.chargeable_inr) == (
        "FLT-0001",
        "PLN-0001",
        2900,
    )
    assert rig.store.get(RESERVATIONS, "RSV-0001")["depot"] == "hubli"  # the clinic's own depot
    assert rig.store.get(OUTBOX, "NTF-0001")["template"] == "visit_booked"
    assert len(outcome["say"].split()) <= 35 and "TKT-0001" in outcome["say"]


def test_executing_twice_returns_the_saved_outcome_and_writes_nothing_more(rig: Rig) -> None:
    plan_id = rig.ready()["plan_id"]

    first = rig.engine.execute(plan_id, confirmation="yes")
    second = rig.engine.execute(plan_id, confirmation="yes")

    assert second == first
    assert len(rig.tickets.list_tickets()) == len(rig.tickets.list_faults()) == 1
    assert [rig.count(c) for c in (RESERVATIONS, VISITS, OUTBOX)] == [1, 1, 1]


def test_a_plan_cut_short_resumes_without_repeating_finished_steps(rig: Rig) -> None:
    """A restart mid-plan leaves it "executing". Running it again reuses each stored result."""
    plan_id = rig.ready()["plan_id"]
    first = rig.engine.execute(plan_id, confirmation="yes")
    plan = rig.engine.get(plan_id)
    rig.store.put("plans", plan_id, {**plan, "status": "executing", "results": []})

    again = rig.engine.execute(plan_id, confirmation="yes")

    assert again["results"] == first["results"]
    assert len(rig.tickets.list_tickets()) == 1 and rig.count(VISITS) == 1
    assert rig.store.get(OPERATIONS, step_key(plan_id, "create_ticket"))["result"]["ref"] == (
        "TKT-0001"
    )


def test_a_plan_that_is_still_collecting_cannot_be_executed(rig: Rig) -> None:
    view = rig.engine.propose("fault_to_visit", {"symptom": "x"}, session_id="s1")

    outcome = rig.engine.execute(view["plan_id"], confirmation="yes")

    assert outcome["status"] == "not_confirmed" and rig.tickets.list_faults() == []
    with pytest.raises(LookupError):
        rig.engine.execute("PLN-9999", confirmation="yes")


def test_a_failed_critical_step_undoes_the_finished_steps_newest_first(rig: Rig) -> None:
    def no_gateway(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("sms gateway at 10.0.0.7 refused the connection")

    rig.engine.ops.queue_message = no_gateway  # the last step, after everything is booked
    plan_id = rig.ready()["plan_id"]
    seen: list[dict[str, Any]] = []

    outcome = rig.engine.execute(plan_id, confirmation="yes", on_step=seen.append)

    assert outcome["status"] == "failed"
    assert statuses(outcome) == {
        "log_fault": "done",  # a fault that happened stays on record
        "check_entitlement": "done",
        "create_ticket": "compensated",
        "reserve_part": "compensated",
        "book_visit": "compensated",
        "notify_clinic": "failed",
    }
    ticket = rig.tickets.get_ticket("TKT-0001")
    assert ticket.status == "cancelled" and "PLN-0001" in ticket.notes[0]  # cancelled, not deleted
    assert rig.store.get(RESERVATIONS, "RSV-0001")["status"] == "released"
    assert rig.store.get(VISITS, "VIS-0001")["status"] == "cancelled"
    assert rig.count(UNIT_HOLDS) == rig.count(SLOT_CLAIMS) == rig.count(OUTBOX) == 0
    undone = [e["step"] for e in rig.engine.audit.events(plan_id) if e["event"] == "compensated"]
    assert undone == ["book_visit", "reserve_part", "create_ticket"]
    assert {
        "plan_id": plan_id,
        "step": "book_visit",
        "status": "compensated",
        "ref": "VIS-0001",
    } in ([{k: v for k, v in event.items() if k != "detail"} for event in seen])
    # Nothing internal reaches the user, and the freed slot can be booked by someone else.
    assert "10.0.0.7" not in str(outcome) and "nothing was booked" in outcome["say"]
    assert rig.run(FREE_VISIT)["results"][4]["detail"] == "Monday 7 December morning, 10 to 12"


def test_a_failed_first_step_leaves_nothing_behind() -> None:
    class Broken(SqliteTicketStore):
        def log_fault(self, data):  # type: ignore[no-untyped-def]
            raise RuntimeError("disk full")

    rig = Rig(Broken())

    outcome = rig.run()

    assert outcome["status"] == "failed"
    assert statuses(outcome)["log_fault"] == "failed"
    assert set(list(statuses(outcome).values())[1:]) == {"skipped"}
    assert rig.tickets.list_tickets() == [] and rig.count(OUTBOX) == 0


def test_no_free_slot_gives_a_partial_plan_and_the_clinic_is_still_told(rig: Rig) -> None:
    view = rig.ready(NO_ENGINEER)
    assert "dispatch desk" in view["readback"]

    outcome = rig.engine.execute(view["plan_id"], confirmation="yes")

    assert outcome["status"] == "partial"
    assert statuses(outcome) == {
        "log_fault": "done",
        "check_entitlement": "done",
        "create_ticket": "done",
        "book_visit": "failed",
        "notify_clinic": "done",
    }
    ticket = rig.tickets.get_ticket("TKT-0001")
    assert ticket.status == "open" and "no engineer slot is free by 13 December" in ticket.notes[0]
    assert rig.store.get(OUTBOX, "NTF-0001")["template"] == "visit_time_to_follow"
    assert "dispatch desk will schedule the visit" in outcome["say"]


def test_a_slot_taken_between_the_readback_and_the_yes_falls_to_the_next_one(rig: Rig) -> None:
    view = rig.ready()
    rig.store.create(SLOT_CLAIMS, "eng-ravi_2026-12-07_morning", {"ticket_id": "TKT-9999"})

    outcome = rig.engine.execute(view["plan_id"], confirmation="yes")

    assert outcome["results"][4]["detail"] == "Monday 7 December afternoon, 2 to 4"


def test_two_plans_never_get_the_same_slot_or_the_same_unit_of_stock(rig: Rig) -> None:
    first, second = rig.run(), rig.run({**VISIT, "serial": "P12-483915"})

    visits = [rig.store.get(VISITS, o["results"][4]["ref"])["slot_id"] for o in (first, second)]
    units = [rig.store.get(RESERVATIONS, o["results"][3]["ref"])["unit"] for o in (first, second)]
    assert len(set(visits)) == 2 and units == ["BP-52_hubli_1", "BP-52_hubli_2"]


def test_stock_runs_out_at_the_near_depot_then_the_next_then_backorder(rig: Rig) -> None:
    ops = rig.engine.ops
    held = [ops.reserve_part("BP-52", f"TKT-{n:04d}", near="hubli") for n in range(8)]

    assert [r["depot"] for r in held] == ["hubli"] * 2 + ["blr"] * 5 + [None]
    assert held[-1]["status"] == "backorder"
    ops.release_reservation(held[0]["id"])
    assert ops.reserve_part("BP-52", "TKT-0100", near="hubli")["unit"] == "BP-52_hubli_1"


def test_a_backordered_part_makes_the_plan_partial(rig: Rig) -> None:
    for n in range(7):
        rig.engine.ops.reserve_part("BP-52", f"TKT-{n:04d}", near="hubli")

    outcome = rig.run()

    assert outcome["status"] == "partial"
    assert outcome["results"][3]["status"] == "done" and outcome["results"][3]["degraded"]
    assert "BP-52 is on backorder" in outcome["say"]


def test_a_passing_database_error_is_retried_with_backoff(rig: Rig) -> None:
    real = rig.tickets.create_ticket
    calls: list[int] = []

    def flaky(data: TicketCreate):  # type: ignore[no-untyped-def]
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        return real(data)

    rig.tickets.create_ticket = flaky  # type: ignore[method-assign]

    outcome = rig.run()

    assert outcome["status"] == "done" and len(rig.tickets.list_tickets()) == 1
    assert rig.waits == [0.15, 0.6]
    attempts = [e for e in rig.engine.audit.events("PLN-0001") if e.get("step") == "create_ticket"]
    assert [e["event"] for e in attempts] == ["step_attempt"] * 3 + ["step_done"]


def test_an_error_that_keeps_coming_fails_the_step_after_three_attempts(rig: Rig) -> None:
    def down(_data: TicketCreate):  # type: ignore[no-untyped-def]
        raise TimeoutError("ticketing did not answer")

    rig.tickets.create_ticket = down  # type: ignore[method-assign]

    outcome = rig.run()

    assert outcome["status"] == "failed" and rig.waits == [0.15, 0.6]
    assert statuses(outcome)["create_ticket"] == "failed"
    assert statuses(outcome)["reserve_part"] == "skipped"


# -- cancel, status, audit ---------------------------------------------------


def test_a_plan_can_be_cancelled_only_before_it_runs(rig: Rig) -> None:
    waiting = rig.ready(FREE_VISIT)["plan_id"]
    assert rig.engine.cancel(waiting, session_id="s1") == {
        "plan_id": waiting,
        "status": "cancelled",
    }
    assert rig.engine.execute(waiting, confirmation="yes")["status"] == "cancelled"
    assert rig.tickets.list_faults() == []

    done = rig.run()["plan_id"]
    assert rig.engine.cancel(done, session_id="s1")["status"] == "done"


def test_status_looks_up_every_kind_of_reference(rig: Rig) -> None:
    rig.run()

    kinds = {ref: rig.engine.status(ref)["kind"] for ref in ("TKT-0001", "flt-0001", "PLN-0001")}
    assert kinds == {"TKT-0001": "ticket", "flt-0001": "fault", "PLN-0001": "plan"}
    assert rig.engine.status("VIS-0001") == {
        "kind": "visit",
        "ref": "VIS-0001",
        "status": "booked",
        "summary": "Monday 7 December morning, 10 to 12",
    }
    assert rig.engine.status("RSV-0001")["status"] == "held"
    assert rig.engine.status("NTF-0001")["status"] == "queued"
    assert rig.engine.status("TKT-9999") is None and rig.engine.status("nonsense") is None


def test_the_audit_log_tells_the_whole_story_and_cites_the_knowledge_used(rig: Rig) -> None:
    plan_id = rig.run()["plan_id"]

    events = rig.engine.audit.events(plan_id)

    assert [e["event"] for e in events[:2]] == ["proposed", "confirmed"]
    assert events[1]["confirm_utterance"] == "yes, go ahead"
    assert events[1]["request_hash"] == events[0]["request_hash"]
    assert "warranty-policy@2.0.0" in events[0]["kb_sources"]
    assert "service-plans-2025@2.4.0" in events[0]["kb_sources"]
    done = {e["step"]: e for e in events if e["event"] in ("step_done", "notified")}
    assert done["create_ticket"]["outcome_ref"] == "TKT-0001"
    assert done["create_ticket"]["idempotency_key"] == step_key(plan_id, "create_ticket")
    assert done["notify_clinic"]["event"] == "notified" and events[-1] is done["notify_clinic"]
    assert rig.engine.audit.verify(plan_id)


@pytest.mark.parametrize("damage", ["edit", "remove"])
def test_tampering_with_the_audit_log_is_detected(rig: Rig, damage: str) -> None:
    plan_id = rig.run()["plan_id"]
    target = f"{plan_id}-004"
    if damage == "edit":
        rig.store.put(
            "audit", target, {**rig.store.get("audit", target), "outcome_ref": "FLT-0666"}
        )
    else:
        rig.store.delete("audit", target)

    assert not rig.engine.audit.verify(plan_id)


# -- single-record workflows (ticket, fault) ----------------------------------


def test_a_single_ticket_is_saved_once_per_session_and_details(rig: Rig) -> None:
    """The duplicate found in the audit: the same ticket confirmed twice gave two tickets."""
    details = {"summary": "Printer jam", "priority": "high", "session_id": "s1"}

    first = rig.engine.run_single("ticket", details, "s1")
    again = rig.engine.run_single("ticket", details, "s1")
    other_session = rig.engine.run_single("ticket", {**details, "session_id": "s2"}, "s2")
    other_details = rig.engine.run_single("ticket", {**details, "summary": "Paper out"}, "s1")

    assert first["record"]["id"] == "TKT-0001" and "duplicate" not in first
    assert again["record"] == first["record"] and again["duplicate"] is True
    assert [other_session["record"]["id"], other_details["record"]["id"]] == [
        "TKT-0002",
        "TKT-0003",
    ]
    assert rig.tickets.get_ticket("TKT-0001").plan_id == first["plan_id"]
    assert [e["event"] for e in rig.engine.audit.events(first["plan_id"])] == [
        "proposed",
        "confirmed",
        "step_attempt",
        "step_done",
    ]


def test_a_plain_fault_log_checks_the_serial_and_the_code(rig: Rig) -> None:
    good = rig.engine.check_single(
        "fault", {"device_id": "p12 483901", "fault_code": "e 204", "description": "hot"}, "s1"
    )
    bad = rig.engine.check_single(
        "fault", {"device_id": "P12-483907", "fault_code": "E-999", "description": "hot"}, "s1"
    )
    unregistered = rig.engine.check_single(
        "fault", {"device_id": "P12-999999", "description": "hot"}, "s1"
    )

    assert good.ready and (good.slots["device_id"], good.slots["fault_code"]) == (
        "P12-483901",
        "E-204",
    )
    assert [item["name"] for item in bad.invalid] == ["device_id", "fault_code"]
    assert unregistered.ready and unregistered.slots["_registered"] is False


# -- latency -----------------------------------------------------------------


def test_a_plan_executes_well_inside_the_latency_budget(tmp_path: Path) -> None:
    """Design target: p95 under 1.5 s. Measured on a SQLite file, as in local development."""
    engine = PlanEngine(
        SqliteTicketStore(tmp_path / "t.db"),
        SqliteDocStore(tmp_path / "w.db"),
        load_facts(KNOWLEDGE),
        clock=lambda: NOON,
    )
    took: list[float] = []
    for n in range(50):
        view = engine.propose("fault_to_visit", NO_ENGINEER, session_id=f"s{n}")
        started = time.perf_counter()
        engine.execute(view["plan_id"], confirmation="yes")
        took.append(time.perf_counter() - started)

    assert sorted(took)[int(len(took) * 0.95) - 1] < 1.5


def test_consent_to_pay_does_not_carry_over_to_another_device(rig: Rig) -> None:
    plan_id = rig.ready()["plan_id"]  # the customer agreed to pay for P12-483901

    same = rig.engine.propose(
        "fault_to_visit", {"serial": "p12 483901"}, session_id="s1", plan_id=plan_id
    )
    other = rig.engine.propose(
        "fault_to_visit",
        {"serial": "P12-610233", "part": "PC-10"},
        session_id="s1",
        plan_id=plan_id,
    )

    assert same["status"] == "awaiting_confirmation"  # the same serial, written differently
    assert other["status"] == "collecting"
    assert other["missing_slots"][0]["name"] == "customer_consent"
    assert "customer_consent" not in rig.engine.get(plan_id)["slots"]


def test_a_request_that_names_a_finished_plan_starts_a_new_one(rig: Rig) -> None:
    done = rig.run()["plan_id"]

    view = rig.engine.propose("fault_to_visit", FREE_VISIT, session_id="s1", plan_id=done)

    assert view["plan_id"] != done and view["status"] == "awaiting_confirmation"
    assert rig.engine.get(done)["status"] == "done"
