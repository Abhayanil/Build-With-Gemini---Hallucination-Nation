"""The plan tools behind the confirmation gate: nothing runs without the user's yes."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import pytest

from conftest import FakeKB, FakeTickets
from voice_agent.contracts import GroundedAnswer
from voice_agent.live import ToolDispatcher
from voice_agent.live.tools import TOOL_FAILED

# In warranty, so there is nothing to pay and no consent to collect.
VISIT = {"serial": "P12-483915", "fault_code": "E-204", "symptom": "battery overheating"}


class NoAnswers:
    async def answer(self, question: str, *, language: str, session_id: str) -> GroundedAnswer:
        return GroundedAnswer(answered=False, reason="none")


@pytest.fixture
def events() -> list[dict[str, Any]]:
    return []


def make(tickets: FakeTickets, events: list[dict[str, Any]], session: str = "s1") -> ToolDispatcher:
    async def emit(event: dict[str, Any]) -> None:
        json.dumps(event)  # every event must be JSON-serialisable
        events.append(event)

    return ToolDispatcher(FakeKB(), tickets, NoAnswers(), session, "hi", emit)


def of_type(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [event for event in events if event["type"] == kind]


async def propose(tools: ToolDispatcher, slots: dict[str, Any] | None = None, **more: Any):
    args = {"workflow": "fault_to_visit", "slots": dict(VISIT if slots is None else slots), **more}
    return await tools.dispatch("propose_plan", args)


async def ready(tools: ToolDispatcher) -> str:
    result = await propose(tools)
    assert result["status"] == "awaiting_confirmation"
    return result["plan_id"]


def agree(tools: ToolDispatcher, words: str = "Haan, kar do.") -> None:
    """The agent reads the plan back, then the user answers."""
    tools.confirmations.agent_spoke()
    tools.confirmations.user_said(words)


async def execute(tools: ToolDispatcher, plan_id: str) -> dict[str, Any]:
    return await tools.dispatch("execute_plan", {"plan_id": plan_id})


async def test_propose_asks_for_what_is_missing_and_shows_no_card(tickets, events):
    tools = make(tickets, events)

    result = await propose(tools, {"fault_code": "E-204"})

    assert result["status"] == "collecting"
    assert result["missing_slots"][0]["name"] == "serial"
    assert "ask ONLY the first item in missing_slots" in result["instruction"]
    assert of_type(events, "confirm") == [] and tools.confirmations.pending is None
    json.dumps(result)


async def test_a_follow_up_call_without_the_plan_id_continues_the_open_plan(tickets, events):
    tools = make(tickets, events)
    first = await propose(tools, {"symptom": "battery overheating"})

    second = await propose(tools, {"serial": "P12-483915"})  # the model dropped the plan_id

    assert second["plan_id"] == first["plan_id"] and second["status"] == "awaiting_confirmation"


async def test_a_ready_plan_opens_a_confirm_card_and_saves_nothing(tickets, events):
    tools = make(tickets, events)

    result = await propose(tools)

    assert result["status"] == "awaiting_confirmation" and "P12, 48, 39, 15" in result["readback"]
    assert "card" not in result and "hash" not in result  # for the browser and the gate only
    (card,) = of_type(events, "confirm")
    assert card["kind"] == "fault_to_visit" and card["id"] == tools.confirmations.pending.id
    assert card["details"]["title"] == "Engineer visit for P12-483915"
    assert [step["name"] for step in card["details"]["steps"]][-1] == "notify_clinic"
    assert tickets.tickets == [] and tickets.faults == []
    json.dumps(result)


async def test_execute_runs_only_after_the_read_back_and_a_spoken_yes(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)

    early = await execute(tools, plan_id)  # the model did not wait for the user
    assert early["status"] == "not_confirmed" and "readback" in early
    assert tickets.tickets == [] and tickets.faults == []

    agree(tools)
    result = await execute(tools, plan_id)

    assert result["status"] == "done" and len(tickets.tickets) == len(tickets.faults) == 1
    assert [r["step"] for r in result["results"] if r.get("ref")] == [
        "log_fault",
        "create_ticket",
        "reserve_part",
        "book_visit",
        "notify_clinic",
    ]
    assert "TKT-0001" in result["say"]
    assert tickets.tickets[0].session_id == "s1" and tickets.tickets[0].chargeable_inr == 0
    json.dumps(result)


@pytest.mark.parametrize(
    "answer", ["haan... nahi, ruko", "No, wait.", "Change it to the afternoon.", "what?"]
)
async def test_anything_but_a_clear_yes_runs_nothing(tickets, events, answer):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools, answer)

    result = await execute(tools, plan_id)

    assert result["status"] == "not_confirmed" and tickets.faults == []
    # The refusal asks for a fresh read-back, and a yes after that does count.
    agree(tools, "yes")
    assert (await execute(tools, plan_id))["status"] == "done"


async def test_a_yes_before_the_read_back_does_not_count(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    tools.confirmations.user_said("yes yes yes")

    assert (await execute(tools, plan_id))["status"] == "not_confirmed"
    assert tickets.faults == []


async def test_a_slot_changed_after_the_read_back_needs_its_own_yes(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools)  # yes to the first version...

    changed = await propose(tools, {"preferred_window": "afternoon"}, plan_id=plan_id)
    result = await execute(tools, plan_id)  # ...but the plan is different now

    assert changed["status"] == "awaiting_confirmation" and "afternoon" in changed["readback"]
    assert result["status"] == "not_confirmed" and tickets.faults == []
    cards = of_type(events, "confirm")
    assert len(cards) == 2 and cards[0]["id"] != cards[1]["id"]
    agree(tools)
    done = await execute(tools, plan_id)
    assert done["status"] == "done" and "afternoon, 2 to 4" in done["say"]


async def test_proposing_the_same_plan_again_keeps_the_users_yes(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools)

    await propose(tools, plan_id=plan_id)  # the model repeats itself; nothing changed

    assert len(of_type(events, "confirm")) == 1
    assert (await execute(tools, plan_id))["status"] == "done"


async def test_a_plan_that_goes_back_to_collecting_closes_its_card(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    card_id = tools.confirmations.pending.id
    agree(tools)

    result = await propose(tools, {"serial": "P12-483907"}, plan_id=plan_id)  # misheard

    assert result["status"] == "collecting" and result["invalid_slots"][0]["name"] == "serial"
    assert {"type": "confirm_done", "id": card_id, "outcome": "replaced"} in events
    assert (await execute(tools, plan_id))["status"] == "not_confirmed" and tickets.faults == []


async def test_the_yes_expires(tickets, events):
    tools = make(tickets, events)
    now = [0.0]
    tools.confirmations.clock = lambda: now[0]
    plan_id = await ready(tools)
    card_id = tools.confirmations.pending.id
    agree(tools)
    now[0] = tools.confirmations.ttl + 1

    result = await execute(tools, plan_id)

    assert result["status"] == "not_confirmed" and tickets.faults == []
    assert {"type": "confirm_done", "id": card_id, "outcome": "expired"} in events
    # Proposing again opens a fresh card, which needs a fresh yes.
    await propose(tools, plan_id=plan_id)
    assert len(of_type(events, "confirm")) == 2
    assert (await execute(tools, plan_id))["status"] == "not_confirmed"


async def test_the_confirm_button_counts_as_yes_and_cancel_does_not(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    assert tools.confirmations.press(tools.confirmations.pending.id, accept=True)
    assert (await execute(tools, plan_id))["status"] == "done"

    other = make(FakeTickets(), events)
    plan_id = await ready(other)
    assert other.confirmations.press(other.confirmations.pending.id, accept=False)
    agree(other)
    assert (await execute(other, plan_id))["status"] == "not_confirmed"


async def test_a_ticket_yes_cannot_run_a_plan_and_a_plan_yes_cannot_raise_a_ticket(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    plan_card = tools.confirmations.pending.id
    agree(tools)

    as_ticket = await tools.dispatch("create_ticket", {"confirmation_id": plan_card})
    assert "Invalid arguments" in as_ticket["error"] and tickets.tickets == []

    ticket = await tools.dispatch("create_ticket", {"summary": "Printer jam"})  # replaces the card
    agree(tools)
    assert (await execute(tools, plan_id))["status"] == "not_confirmed"
    assert tickets.faults == [] and ticket["status"] == "confirmation_required"


async def test_repeating_execute_returns_the_saved_outcome(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools)

    first = await execute(tools, plan_id)
    second = await execute(tools, plan_id)

    assert second == first and len(tickets.tickets) == 1
    assert len(of_type(events, "action")) == 1


async def test_the_browser_sees_each_step_and_then_the_outcome(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools)

    await execute(tools, plan_id)

    steps = [(e["step"], e["status"]) for e in of_type(events, "plan_step")]
    assert steps[:2] == [("log_fault", "started"), ("log_fault", "done")]
    assert steps[-1] == ("notify_clinic", "done") and len(steps) == 12
    (action,) = of_type(events, "action")
    assert action["kind"] == "plan" and action["record"]["id"] == plan_id
    assert action["record"]["status"] == "done"
    # In order: the card closes, the steps tick by, then the outcome.
    kinds = [e["type"] for e in events if e["type"] in ("confirm_done", "plan_step", "action")]
    assert kinds == ["confirm_done", *["plan_step"] * 12, "action"]


async def test_a_plan_cut_off_by_the_user_still_finishes_and_makes_one_of_each_record(events):
    """Barge-in cancels the tool call. The plan must finish and never run twice."""
    release = threading.Event()

    class SlowTickets(FakeTickets):
        def create_ticket(self, data):
            release.wait(timeout=2)
            return super().create_ticket(data)

    tickets = SlowTickets()
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools)

    call = asyncio.create_task(execute(tools, plan_id))
    await asyncio.sleep(0.05)  # the plan is now running in its thread
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    release.set()
    async with asyncio.timeout(2):
        while not of_type(events, "action"):
            await asyncio.sleep(0.01)

    again = await execute(tools, plan_id)
    assert again["status"] == "done" and again["results"][2]["ref"] == "TKT-0001"
    assert len(tickets.tickets) == len(tickets.faults) == 1


async def test_a_failed_plan_says_so_without_leaking_the_cause(events):
    class Broken(FakeTickets):
        def create_ticket(self, data):
            raise RuntimeError("project hallucination-prod-1234 quota exceeded")

    tickets = Broken()
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools)

    result = await execute(tools, plan_id)

    assert result["status"] == "failed" and "nothing was booked" in result["say"]
    assert "hallucination-prod-1234" not in json.dumps(result) + json.dumps(events)


async def test_cancel_plan_drops_the_plan_and_its_card(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    card_id = tools.confirmations.pending.id

    result = await tools.dispatch("cancel_plan", {"plan_id": plan_id})

    assert result == {"plan_id": plan_id, "status": "cancelled"}
    assert {"type": "confirm_done", "id": card_id, "outcome": "declined"} in events
    agree(tools)
    assert (await execute(tools, plan_id))["status"] == "cancelled" and tickets.faults == []
    # The next request starts a new plan rather than reviving the cancelled one.
    assert (await propose(tools))["plan_id"] != plan_id


async def test_one_session_cannot_run_or_cancel_another_sessions_plan(tickets, events):
    mine = make(tickets, events)
    plan_id = await ready(mine)
    theirs = ToolDispatcher(
        FakeKB(), tickets, NoAnswers(), "s2", "hi", mine._emit, plans=mine._plans
    )

    for tool in ("execute_plan", "cancel_plan"):
        result = await theirs.dispatch(tool, {"plan_id": plan_id})
        assert result == {"error": TOOL_FAILED}
    assert tickets.faults == [] and mine._plans.get(plan_id)["status"] == "awaiting_confirmation"


async def test_get_status_reads_any_reference(tickets, events):
    tools = make(tickets, events)
    plan_id = await ready(tools)
    agree(tools)
    await execute(tools, plan_id)

    ticket = await tools.dispatch("get_status", {"ref": "tkt-0001"})
    missing = await tools.dispatch("get_status", {"ref": "VIS-0999"})

    assert (ticket["kind"], ticket["status"]) == ("ticket", "open")
    assert missing["status"] == "not_found"
    assert (await tools.dispatch("get_status", {"ref": plan_id}))["status"] == "done"


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("propose_plan", {"slots": VISIT}),  # no workflow
        ("propose_plan", {"workflow": "fault_to_visit", "slots": "P12-483915"}),
        ("execute_plan", {}),
        ("get_status", {"ref": ""}),
    ],
)
async def test_bad_plan_arguments_are_reported_not_raised(tickets, events, name, args):
    result = await make(tickets, events).dispatch(name, args)

    assert "Invalid arguments" in result["error"]


async def test_a_workflow_the_model_may_not_start_is_refused(tickets, events):
    result = await make(tickets, events).dispatch(
        "propose_plan", {"workflow": "ticket", "slots": {"summary": "sneaky"}}
    )

    assert result == {"error": TOOL_FAILED} and tickets.tickets == []
