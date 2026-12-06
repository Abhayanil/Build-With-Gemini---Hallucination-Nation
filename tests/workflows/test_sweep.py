"""Later work: part holds that run out after 72 hours, and sending the queued messages.

Time is the rig's clock, moved by the test; nothing here sleeps or reads the real time.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from workflow_rig import NOON, Rig

from voice_agent.workflows.backends import (
    HOLD_EXPIRIES,
    HOLD_HOURS,
    OUTBOX,
    RESERVATIONS,
    SEND_CLAIM_SECONDS,
    SEND_CLAIMS,
    SEND_MAX_ATTEMPTS,
    SEND_RETRY_SECONDS,
    UNIT_HOLDS,
)
from voice_agent.workflows.worker import run_sweeper

# In warranty, so nothing to pay; the fault code calls for a BP-52 battery from Hubli (2 held).
VISIT = {"serial": "P12-483915", "fault_code": "E-204", "symptom": "battery overheating"}
OTHER_VISIT = {**VISIT, "serial": "P12-483901", "customer_consent": True}
ORDER = {"clinic_id": "CLN-001", "items": [{"part_number": "EL-50", "qty": 2}]}
DOA = {"serial": "P12-700118", "reason": "doa", "box_and_accessories_kept": True}
EMPTY = {"holds_expired": [], "messages_sent": [], "messages_retrying": [], "messages_failed": []}


@pytest.fixture
def rig() -> Rig:
    return Rig()


class Gateway:
    """A sender that fails the first `failures` times it is called."""

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.sent: list[str] = []
        self.calls = 0

    def __call__(self, message: dict[str, Any]) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("gateway sms.internal:8443 said 503 for +91-00000-00101")
        self.sent.append(message["id"])


# -- part holds -------------------------------------------------------------------------


def test_a_part_reserved_for_a_visit_is_held_for_72_hours(rig: Rig) -> None:
    rig.run("fault_to_visit", VISIT)

    held = rig.store.get(RESERVATIONS, "RSV-0001")

    assert HOLD_HOURS == 72 and held["status"] == "held"
    assert held["expires_at"] == (NOON + timedelta(hours=72)).isoformat()
    assert held["plan_id"] == "PLN-0001" and held["ticket_id"] == "TKT-0001"


def test_the_sweep_releases_a_hold_only_once_it_has_run_out(rig: Rig) -> None:
    rig.run("fault_to_visit", VISIT)
    rig.engine.sweep()  # sends the message; not what this test is about

    rig.wait(hours=71, minutes=59)
    assert rig.engine.sweep() == EMPTY
    assert rig.store.get(RESERVATIONS, "RSV-0001")["status"] == "held"

    rig.wait(minutes=1)
    assert rig.engine.sweep() == {**EMPTY, "holds_expired": ["RSV-0001"]}

    assert rig.store.get(RESERVATIONS, "RSV-0001")["status"] == "expired"
    assert rig.count(UNIT_HOLDS) == 0  # the battery is back in stock
    assert rig.engine.status("RSV-0001")["status"] == "expired"
    assert rig.engine.sweep() == EMPTY  # and it is released once


def test_an_expiry_is_noted_on_the_ticket_and_in_the_plans_audit_log(rig: Rig) -> None:
    rig.run("fault_to_visit", VISIT)
    rig.wait(hours=72)

    rig.engine.sweep()

    note = rig.tickets.get_ticket("TKT-0001").notes[-1]
    assert "Reservation RSV-0001 for BP-52 ran out after 72 hours" in note
    event = next(e for e in rig.engine.audit.events("PLN-0001") if e["event"] == "hold_expired")
    assert event["outcome_ref"] == "RSV-0001" and event["ts"] == rig.now.isoformat()
    assert rig.engine.audit.verify("PLN-0001")


def test_status_reports_a_hold_as_expired_even_before_the_sweep_runs(rig: Rig) -> None:
    rig.run("fault_to_visit", VISIT)
    rig.wait(hours=72)

    assert rig.engine.status("RSV-0001")["status"] == "expired"
    assert rig.store.get(RESERVATIONS, "RSV-0001")["status"] == "held"  # not swept yet


def test_stock_whose_hold_ran_out_goes_to_the_next_request_without_waiting_for_a_sweep(
    rig: Rig,
) -> None:
    for number in (1, 2):  # take both Hubli batteries
        rig.engine.ops.reserve_part("BP-52", f"TKT-900{number}", near="hubli")
    assert rig.engine.ops.reserve_part("BP-52", "TKT-9003", near="hubli")["depot"] == "blr"

    rig.wait(hours=72)
    fresh = rig.engine.ops.reserve_part("BP-52", "TKT-9004", near="hubli")

    assert fresh["depot"] == "hubli" and fresh["status"] == "held"
    assert rig.store.get(RESERVATIONS, "RSV-0001")["status"] == "expired"
    # The new hold has its own 72 hours from now.
    assert fresh["expires_at"] == (rig.now + timedelta(hours=72)).isoformat()


def test_a_released_or_backordered_reservation_is_not_expired(rig: Rig) -> None:
    held = rig.engine.ops.reserve_part("BP-52", "TKT-9001", near="hubli")
    rig.engine.ops.release_reservation(held["id"])
    waiting = rig.engine.ops.reserve_part("PC-10", "TKT-9002", near="gadag", qty=9)
    assert waiting["status"] == "backorder"

    rig.wait(hours=500)

    assert rig.engine.sweep()["holds_expired"] == []
    assert rig.store.get(RESERVATIONS, held["id"])["status"] == "released"
    assert rig.store.get(RESERVATIONS, waiting["id"])["status"] == "backorder"


def test_stock_allocated_to_an_order_or_a_replacement_never_runs_out(rig: Rig) -> None:
    rig.run("consumables_reorder", ORDER)
    rig.run("rma", DOA)
    holds = rig.count(UNIT_HOLDS)

    rig.wait(days=30)

    assert rig.engine.sweep()["holds_expired"] == []
    assert rig.count(UNIT_HOLDS) == holds == 3
    assert {r["status"] for _, r in rig.store.list(RESERVATIONS)} == {"held"}


def test_two_workers_sweeping_at_once_release_a_hold_once(rig: Rig) -> None:
    rig.run("fault_to_visit", VISIT)
    rig.wait(hours=72)
    # Another worker has claimed this expiry and is part-way through it.
    rig.store.create(HOLD_EXPIRIES, "RSV-0001", {"at": rig.now.isoformat()})

    assert rig.engine.sweep()["holds_expired"] == []
    assert rig.count(UNIT_HOLDS) == 1  # this worker did not touch the unit


# -- the outbox ------------------------------------------------------------------------


def test_a_message_is_queued_by_the_plan_and_sent_by_the_sweep(rig: Rig) -> None:
    rig.run("fault_to_visit", VISIT)
    queued = rig.store.get(OUTBOX, "NTF-0001")
    assert (queued["status"], queued["attempts"], queued["plan_id"]) == ("queued", 0, "PLN-0001")

    rig.wait(seconds=30)
    report = rig.engine.sweep()

    assert report == {**EMPTY, "messages_sent": ["NTF-0001"]}
    sent = rig.store.get(OUTBOX, "NTF-0001")
    assert (sent["status"], sent["attempts"]) == ("sent", 1)
    assert sent["sent_at"] == rig.now.isoformat()
    # The default sender is the demo one, and the row says so.
    assert sent["sent_via"] == "demo (nothing left the server)"
    event = rig.engine.audit.events("PLN-0001")[-1]
    assert (event["event"], event["outcome_ref"]) == ("message_sent", "NTF-0001")
    assert rig.engine.status("NTF-0001")["status"] == "sent"


def test_a_sent_message_is_never_sent_again() -> None:
    gateway = Gateway()
    rig = Rig(sender=gateway)
    rig.run("fault_to_visit", VISIT)

    for _ in range(3):
        rig.engine.sweep()
        rig.wait(hours=1)

    assert gateway.sent == ["NTF-0001"]
    assert rig.store.get(OUTBOX, "NTF-0001")["sent_via"] == "gateway"


def test_a_failed_send_is_retried_later_with_a_growing_wait() -> None:
    gateway = Gateway(failures=2)
    rig = Rig(sender=gateway)
    rig.run("fault_to_visit", VISIT)

    assert rig.engine.sweep() == {**EMPTY, "messages_retrying": ["NTF-0001"]}
    row = rig.store.get(OUTBOX, "NTF-0001")
    assert (row["status"], row["attempts"]) == ("queued", 1)
    assert row["next_attempt_at"] == (NOON + timedelta(seconds=SEND_RETRY_SECONDS)).isoformat()
    # The gateway's own words (a host, a phone number) are not stored with the row.
    assert row["last_error"] == "the gateway refused it or could not be reached"

    rig.wait(seconds=SEND_RETRY_SECONDS - 1)
    assert rig.engine.sweep() == EMPTY and gateway.calls == 1  # not due yet

    rig.wait(seconds=1)
    rig.engine.sweep()  # second try fails too; the wait doubles
    row = rig.store.get(OUTBOX, "NTF-0001")
    due = rig.now + timedelta(seconds=2 * SEND_RETRY_SECONDS)
    assert (row["attempts"], row["next_attempt_at"]) == (2, due.isoformat())

    rig.wait(seconds=2 * SEND_RETRY_SECONDS)
    assert rig.engine.sweep() == {**EMPTY, "messages_sent": ["NTF-0001"]}
    row = rig.store.get(OUTBOX, "NTF-0001")
    assert (row["status"], row["attempts"]) == ("sent", 3)
    assert "last_error" not in row and "next_attempt_at" not in row
    assert gateway.sent == ["NTF-0001"]


def test_a_message_that_keeps_failing_is_marked_failed_for_a_person_to_see() -> None:
    gateway = Gateway(failures=99)
    rig = Rig(sender=gateway)
    rig.run("fault_to_visit", VISIT)

    for _ in range(SEND_MAX_ATTEMPTS + 3):
        rig.engine.sweep()
        rig.wait(hours=2)

    row = rig.store.get(OUTBOX, "NTF-0001")
    assert (row["status"], row["attempts"]) == ("failed", SEND_MAX_ATTEMPTS)
    assert gateway.calls == SEND_MAX_ATTEMPTS  # it stops trying
    events = rig.engine.audit.events("PLN-0001")
    assert events[-1]["event"] == "message_failed" and "sms.internal" not in str(events)
    assert rig.engine.status("NTF-0001")["status"] == "failed"


def test_one_bad_message_does_not_hold_up_the_others() -> None:
    def picky(message: dict[str, Any]) -> None:
        if message["id"] == "NTF-0001":
            raise RuntimeError("bad number")

    rig = Rig(sender=picky)
    rig.run("fault_to_visit", VISIT)
    rig.run("fault_to_visit", OTHER_VISIT)

    report = rig.engine.sweep()

    assert report["messages_retrying"] == ["NTF-0001"] and report["messages_sent"] == ["NTF-0002"]


def test_a_try_another_worker_is_making_is_left_alone_then_taken_over_if_it_never_ends() -> None:
    gateway = Gateway()
    rig = Rig(sender=gateway)
    rig.run("fault_to_visit", VISIT)
    rig.store.create(SEND_CLAIMS, "NTF-0001-1", {"at": rig.now.isoformat()})  # the other worker

    rig.wait(seconds=SEND_CLAIM_SECONDS - 1)
    assert rig.engine.sweep() == EMPTY and gateway.calls == 0

    rig.wait(seconds=1)  # it has been too long: that try is written off
    assert rig.engine.sweep() == {**EMPTY, "messages_retrying": ["NTF-0001"]}
    assert rig.store.get(OUTBOX, "NTF-0001")["last_error"] == "an earlier try did not finish"
    assert gateway.calls == 0

    rig.wait(seconds=SEND_RETRY_SECONDS)
    assert rig.engine.sweep()["messages_sent"] == ["NTF-0001"] and gateway.calls == 1


def test_a_plan_that_failed_or_is_waiting_for_approval_has_nothing_to_send(rig: Rig) -> None:
    view = rig.ready("rma", {"serial": "P12-700118", "reason": "unwanted", "sealed_box": True})
    rig.engine.execute(view["plan_id"], confirmation="yes")  # pending approval

    assert rig.engine.sweep() == EMPTY and rig.count(OUTBOX) == 0


def test_the_outbox_route_shows_rows_with_the_number_masked(rig: Rig) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from voice_agent.workflows import build_workflow_router

    rig.run("consumables_reorder", ORDER)
    rig.engine.sweep()
    app = FastAPI()
    app.include_router(build_workflow_router(rig.engine))

    with TestClient(app) as client:
        (row,) = client.get("/api/outbox").json()["messages"]

    assert (row["id"], row["status"], row["template"]) == ("NTF-0001", "sent", "order_placed")
    assert row["to"] == "...01" and "00000" not in str(row)


# -- the worker loop -------------------------------------------------------------------


async def test_the_worker_sweeps_on_a_timer_and_survives_a_failed_pass(rig: Rig) -> None:
    rig.run("fault_to_visit", VISIT)
    real_sweep, passes = rig.engine.sweep, []

    def sweep() -> dict[str, list[str]]:
        passes.append(len(passes))
        if len(passes) == 1:
            raise RuntimeError("database briefly away")
        return real_sweep()

    rig.engine.sweep = sweep  # type: ignore[method-assign]
    worker = asyncio.create_task(run_sweeper(rig.engine, 0.01))
    try:
        for _ in range(200):
            if rig.store.get(OUTBOX, "NTF-0001")["status"] == "sent":
                break
            await asyncio.sleep(0.01)
    finally:
        worker.cancel()

    assert len(passes) >= 2 and rig.store.get(OUTBOX, "NTF-0001")["status"] == "sent"
