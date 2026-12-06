from __future__ import annotations

import asyncio
import json
import threading
from datetime import date
from typing import Any

import pytest

from conftest import FakeKB, FakeTickets
from voice_agent.contracts import GroundedAnswer, Source
from voice_agent.live import ToolDispatcher
from voice_agent.live.confirmation import said_yes
from voice_agent.live.tools import FUNCTION_DECLARATIONS, TOOL_FAILED

SOURCE = Source(entry_id="returns-policy", title="Returns Policy", version="1.2.0", path="p.md")


class FakeAnswerer:
    def __init__(self, result: GroundedAnswer | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, str, str]] = []
        self.days: list[date | None] = []

    async def answer(
        self, question: str, *, language: str, session_id: str, as_of: date | None = None
    ) -> GroundedAnswer:
        self.calls.append((question, language, session_id))
        self.days.append(as_of)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def events() -> list[dict[str, Any]]:
    return []


def make(kb, tickets, events, answer: GroundedAnswer | Exception | None = None) -> ToolDispatcher:
    async def emit(event: dict[str, Any]) -> None:
        json.dumps(event)  # every event must be JSON-serialisable
        events.append(event)

    answerer = FakeAnswerer(answer or GroundedAnswer(answered=False, reason="none"))
    return ToolDispatcher(kb, tickets, answerer, "s1", "ta", emit)


def statuses(events: list[dict[str, Any]]) -> list[str]:
    return [e["status"] for e in events if e["type"] == "tool"]


def test_declarations_cover_the_contract():
    assert [d.name for d in FUNCTION_DECLARATIONS] == [
        "answer_from_knowledge",
        "create_ticket",
        "log_device_fault",
        "propose_plan",
        "execute_plan",
        "cancel_plan",
        "get_status",
        "capture_tip",
    ]


async def test_answer_from_knowledge_emits_sources(kb, tickets, events):
    answer = GroundedAnswer(answered=True, answer="30 days.", sources=[SOURCE])
    result = await make(kb, tickets, events, answer).dispatch(
        "answer_from_knowledge", {"question": "Return window?"}
    )

    assert result["answered"] is True and result["answer"] == "30 days."
    assert result["sources"] == [SOURCE.model_dump()]
    assert events == [
        {"type": "tool", "name": "answer_from_knowledge", "status": "started"},
        {"type": "sources", "sources": [SOURCE.model_dump()]},
        {"type": "tool", "name": "answer_from_knowledge", "status": "done"},
    ]
    json.dumps(result)


async def test_unanswered_question_emits_gap(kb, tickets, events):
    result = await make(kb, tickets, events).dispatch(
        "answer_from_knowledge", {"question": "Unknown thing?"}
    )

    assert result["answered"] is False
    assert {"type": "gap", "question": "Unknown thing?"} in events
    assert not any(e["type"] == "sources" for e in events)
    assert statuses(events) == ["started", "done"]


async def test_a_lookup_that_broke_is_not_reported_as_a_gap(kb, tickets, events):
    broke = GroundedAnswer(answered=False, failed=True, reason="The lookup could not be completed.")
    result = await make(kb, tickets, events, broke).dispatch(
        "answer_from_knowledge", {"question": "Warranty?"}
    )

    assert result["answered"] is False and result["failed"] is True
    assert {"type": "lookup_failed", "question": "Warranty?"} in events
    assert not any(e["type"] == "gap" for e in events)


def test_answer_from_knowledge_takes_an_optional_as_of_date():
    declaration = next(d for d in FUNCTION_DECLARATIONS if d.name == "answer_from_knowledge")
    schema = declaration.parameters_json_schema
    assert "YYYY-MM-DD" in schema["properties"]["as_of"]["description"]
    assert schema["required"] == ["question"]


@pytest.mark.parametrize(
    ("args", "day"),
    [
        ({"question": "Price?"}, None),
        ({"question": "Price?", "as_of": ""}, None),
        ({"question": "Price?", "as_of": "2027-01-01"}, date(2027, 1, 1)),
    ],
)
async def test_as_of_reaches_the_answerer_as_a_date(kb, tickets, events, args, day):
    tools = make(kb, tickets, events)
    await tools.dispatch("answer_from_knowledge", args)
    assert tools._answerer.days == [day]


async def test_a_malformed_as_of_fails_instead_of_answering_for_today(kb, tickets, events):
    tools = make(kb, tickets, events)

    result = await tools.dispatch(
        "answer_from_knowledge", {"question": "Price?", "as_of": "next January"}
    )

    assert "as_of" in result["error"]
    assert tools._answerer.days == []
    assert statuses(events) == ["started", "failed"]


async def test_sources_frame_carries_the_effective_window(kb, tickets, events):
    source = SOURCE.model_copy(update={"effective_to": "2026-12-31"})
    answer = GroundedAnswer(answered=True, answer="38000.", sources=[source])

    await make(kb, tickets, events, answer).dispatch("answer_from_knowledge", {"question": "Q?"})

    frame = next(e for e in events if e["type"] == "sources")
    assert frame["sources"][0]["effective_to"] == "2026-12-31"
    assert frame["sources"][0]["effective_from"] is None


TICKET = {"summary": "Printer jam", "description": "Paper stuck", "priority": "high"}


async def propose(tools: ToolDispatcher, name: str = "create_ticket", args=None) -> str:
    result = await tools.dispatch(name, dict(TICKET if args is None else args))
    assert result["status"] == "confirmation_required"
    return result["confirmation_id"]


def agree(tools: ToolDispatcher, words: str = "Yes, go ahead.") -> None:
    """The agent reads the details back, then the user answers."""
    tools.confirmations.agent_spoke()
    tools.confirmations.user_said(words)


async def test_first_call_only_proposes_and_saves_nothing(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)

    result = await tools.dispatch("create_ticket", dict(TICKET))

    assert tickets.tickets == []
    assert result["status"] == "confirmation_required"
    assert result["details"] == TICKET  # what to read back; no session id
    card = next(e for e in events if e["type"] == "confirm")
    assert card["id"] == result["confirmation_id"] and card["kind"] == "ticket"
    assert card["details"] == TICKET
    assert not [e for e in events if e["type"] == "action"]
    json.dumps(result)


async def test_confirmed_ticket_goes_through_the_store(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    proposal_id = await propose(tools)
    agree(tools)

    # Step 2 carries only the id: the saved details are what gets written.
    result = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})

    assert len(tickets.tickets) == 1
    stored = tickets.tickets[0]
    assert (stored.summary, stored.priority, stored.session_id) == ("Printer jam", "high", "s1")
    assert result["ok"] is True and result["ticket"]["id"] == "TKT-0001"
    action = next(e for e in events if e["type"] == "action")
    assert action["kind"] == "ticket" and action["record"]["id"] == "TKT-0001"
    done = next(e for e in events if e["type"] == "confirm_done")
    assert done == {"type": "confirm_done", "id": proposal_id, "outcome": "confirmed"}
    assert statuses(events) == ["started", "done", "started", "done"]
    json.dumps(result)


@pytest.mark.parametrize(
    "answer",
    [
        None,  # the model calls again without waiting for the user
        "No, wait.",
        "Change the priority to low.",
        "Hmm, what did you say?",
        "नहीं, रुको",
    ],
)
async def test_without_a_clear_yes_nothing_is_saved(kb, tickets: FakeTickets, events, answer):
    tools = make(kb, tickets, events)
    proposal_id = await propose(tools)
    tools.confirmations.agent_spoke()
    if answer is not None:
        tools.confirmations.user_said(answer)

    result = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})

    assert result["status"] == "not_confirmed" and tickets.tickets == []
    # The refusal asks for a fresh read-back: a yes heard before it does not count...
    tools.confirmations.user_said("yes")
    again = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})
    assert again["status"] == "not_confirmed" and tickets.tickets == []
    # ...but a yes after the agent asks again does.
    agree(tools, "ठीक है, कर दो")
    final = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})
    assert final["ok"] is True and len(tickets.tickets) == 1


async def test_a_yes_before_the_read_back_does_not_count(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    proposal_id = await propose(tools)
    tools.confirmations.user_said("yes yes yes")  # the agent has not read anything back yet

    result = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})

    assert result["status"] == "not_confirmed" and tickets.tickets == []


async def test_repeating_a_confirmed_call_never_writes_twice(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    proposal_id = await propose(tools)
    agree(tools)

    first = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})
    second = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})

    assert second == first and len(tickets.tickets) == 1


async def test_changed_details_need_their_own_yes(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    old_id = await propose(tools)
    agree(tools)  # yes to the first version...
    new_id = await propose(tools, args={**TICKET, "priority": "low"})  # ...then a change

    stale = await tools.dispatch("create_ticket", {"confirmation_id": old_id, **TICKET})
    assert stale["status"] == "confirmation_required" and tickets.tickets == []
    assert stale["confirmation_id"] not in (old_id, new_id)

    agree(tools)
    result = await tools.dispatch("create_ticket", {"confirmation_id": stale["confirmation_id"]})
    assert result["ok"] is True and tickets.tickets[0].priority == "high"


async def test_a_confirmation_id_cannot_run_a_different_tool(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    proposal_id = await propose(tools)
    agree(tools)

    result = await tools.dispatch("log_device_fault", {"confirmation_id": proposal_id})

    assert "Invalid arguments" in result["error"]
    assert tickets.tickets == [] and tickets.faults == []


async def test_a_proposal_expires(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    now = [0.0]
    tools.confirmations.clock = lambda: now[0]
    proposal_id = await propose(tools)
    agree(tools)
    now[0] = tools.confirmations.ttl + 1

    result = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id, **TICKET})

    assert result["status"] == "confirmation_required" and tickets.tickets == []
    assert {"type": "confirm_done", "id": proposal_id, "outcome": "expired"} in events


async def test_confirm_button_counts_as_yes_and_cancel_drops_it(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    proposal_id = await propose(tools)
    assert tools.confirmations.press("someone-elses-id", accept=True) is False
    assert tools.confirmations.press(proposal_id, accept=True) is True
    result = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})
    assert result["ok"] is True

    cancelled = await propose(tools)
    assert tools.confirmations.press(cancelled, accept=False) is True
    agree(tools)
    result = await tools.dispatch("create_ticket", {"confirmation_id": cancelled, **TICKET})
    assert result["status"] == "confirmation_required" and len(tickets.tickets) == 1


async def test_log_device_fault(kb, tickets: FakeTickets, events):
    tools = make(kb, tickets, events)
    fault = {
        "device_id": "P12-483901",
        "fault_code": "E-204",
        "description": "No power",
        "location": "Hubli",
    }
    proposal_id = await propose(tools, "log_device_fault", fault)
    assert tickets.faults == []
    assert next(e for e in events if e["type"] == "confirm")["kind"] == "fault"
    agree(tools, "howdu, maadi")

    result = await tools.dispatch("log_device_fault", {"confirmation_id": proposal_id})

    assert tickets.faults[0].device_id == "P12-483901"
    assert result["fault"]["id"] == "FLT-0001"
    action = next(e for e in events if e["type"] == "action")
    assert action["kind"] == "fault" and action["record"]["fault_code"] == "E-204"


async def test_a_write_cut_off_by_the_user_still_finishes_and_reports(kb, events):
    """Talking over the agent cancels the tool call. The record must not be saved silently."""
    release = threading.Event()

    class SlowTickets(FakeTickets):
        def create_ticket(self, data):
            release.wait(timeout=2)
            return super().create_ticket(data)

    tickets = SlowTickets()
    tools = make(kb, tickets, events)
    proposal_id = await propose(tools)
    agree(tools)

    call = asyncio.create_task(tools.dispatch("create_ticket", {"confirmation_id": proposal_id}))
    await asyncio.sleep(0.05)  # the write is now running in its thread
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    release.set()
    async with asyncio.timeout(2):
        while not [e for e in events if e["type"] == "action"]:
            await asyncio.sleep(0.01)

    assert len(tickets.tickets) == 1
    # The model can ask again and gets the saved record, not a second ticket.
    again = await tools.dispatch("create_ticket", {"confirmation_id": proposal_id})
    assert again["ticket"]["id"] == "TKT-0001" and len(tickets.tickets) == 1


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("Yes", True),
        ("yeah go ahead", True),
        ("OK.", True),
        ("haan ji, kar do", True),
        ("हाँ", True),
        ("ठीक है", True),
        ("ಹೌದು, ಮಾಡಿ", True),
        ("ஆமா, சரி", True),
        ("", False),
        ("no", False),
        ("yes... no wait", False),
        ("not ok", False),
        ("nahi", False),
        ("ಬೇಡ", False),
        ("வேண்டாம்", False),
        ("yesterday the printer jammed", False),
        ("what is the warranty?", False),
        # The other six languages
        ("hoy kara", True),
        ("होय, चालेल", True),
        ("হ্যাঁ করুন", True),
        ("അതെ", True),
        ("ହଁ", True),
        ("ଠିକ ଅଛି", True),
        ("kar do na", True),
        ("nako", False),
        ("না", False),
        ("വേണ്ട", False),
        ("ନାହିଁ", False),
        ("nahi, ruko", False),
        ("haan nahi", False),
        ("हो का?", False),
        # Questions and ordinary sentences are not a yes
        ("sahi hai kya?", False),
        ("kya ye sahi hai", False),
        ("theek hai kya", False),
        ("is that correct?", False),
        ("ji, ek sawal hai", False),
        ("ok so what about the warranty", False),
        ("how do items get replaced", False),
        ("kar doge kya", False),
        ("sari, aana price enna", False),
        ("correct the serial", False),
        # Negated "right"
        ("ঠিক নেই", False),
        ("ଠିକ୍ ନୁହେଁ", False),
        ("thik nuhen", False),
        ("ठीक ना बा", False),
        ("thik na", False),
    ],
)
def test_said_yes(words: str, expected: bool):
    assert said_yes(words) is expected


def test_yes_and_no_word_lists_do_not_overlap():
    from voice_agent.live.confirmation import _NO, _YES

    assert not _YES & _NO


def test_gate_keeps_separate_utterances_apart():
    from voice_agent.live.confirmation import ConfirmationGate

    gate = ConfirmationGate()
    proposal = gate.propose("create_ticket", {})
    gate.agent_spoke()
    gate.user_said("theek hai")
    gate.user_said("nahi")
    assert gate.check("create_ticket", proposal.id)[0] is None


async def test_capture_tip(kb: FakeKB, tickets, events):
    result = await make(kb, tickets, events).dispatch("capture_tip", {"text": "Reseat the cable"})

    assert kb.tips == [("Reseat the cable", "ta", "s1")]
    assert result["ok"] is True and result["tip_id"] == "tip-1"
    assert statuses(events) == ["started", "done"]


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("create_ticket", {"description": "no summary"}),
        ("create_ticket", {"summary": "x", "priority": "urgent"}),
        ("log_device_fault", {"device_id": "POS-17"}),
        ("answer_from_knowledge", {}),
        ("capture_tip", {"text": ""}),
        ("create_ticket", None),
    ],
)
async def test_invalid_args_return_an_error_result(kb, tickets: FakeTickets, events, name, args):
    result = await make(kb, tickets, events).dispatch(name, args)

    assert "Invalid arguments" in result["error"]
    assert statuses(events) == ["started", "failed"]
    assert tickets.tickets == [] and tickets.faults == []


async def test_unknown_tool_and_handler_crash_do_not_raise(kb, tickets, events):
    assert "Unknown tool" in (await make(kb, tickets, events).dispatch("nope", {}))["error"]

    crashing = make(kb, tickets, events, RuntimeError("kb offline"))
    result = await crashing.dispatch("answer_from_knowledge", {"question": "q"})
    assert result == {"error": TOOL_FAILED}  # the exception text is not passed on
    assert statuses(events) == ["started", "failed", "started", "failed"]


FAULT = {"device_id": "p12 4839 01", "fault_code": "e204", "description": "Battery hot"}


async def test_a_fault_is_proposed_with_the_serial_as_recorded_and_as_spoken(kb, tickets, events):
    tools = make(kb, tickets, events)

    result = await tools.dispatch("log_device_fault", dict(FAULT))

    assert result["status"] == "confirmation_required"
    assert result["details"] == {
        "device_id": "P12-483901",
        "fault_code": "E-204",
        "description": "Battery hot",
    }
    # Read back in short groups, never as one long number.
    assert result["say_as"] == {"device_id": "P12, 48, 39, 01", "fault_code": "E, 2 0 4"}
    card = next(e for e in events if e["type"] == "confirm")
    assert card["say_as"] == result["say_as"] and "warning" not in result


@pytest.mark.parametrize(
    ("change", "bad_slot", "candidate"),
    [
        ({"device_id": "P12-483907"}, "device_id", "P12-483901"),  # one digit misheard
        ({"device_id": "the ECG in room 2"}, "device_id", None),
        ({"fault_code": "E-240"}, "fault_code", "E-204"),
    ],
)
async def test_a_value_that_matches_no_record_is_sent_back_not_proposed(
    kb, tickets: FakeTickets, events, change, bad_slot, candidate
):
    tools = make(kb, tickets, events)

    result = await tools.dispatch("log_device_fault", {**FAULT, **change})

    assert result["status"] == "invalid_details" and "confirmation_id" not in result
    (bad,) = result["invalid_slots"]
    assert bad["name"] == bad_slot
    assert (bad["candidates"][:1] or [None])[0] == candidate
    assert tools.confirmations.pending is None and tickets.faults == []
    assert not [e for e in events if e["type"] == "confirm"]
    json.dumps(result)


async def test_a_well_formed_serial_not_on_the_register_is_flagged(kb, tickets, events):
    tools = make(kb, tickets, events)

    result = await tools.dispatch("log_device_fault", {**FAULT, "device_id": "P12-999999"})

    assert result["status"] == "confirmation_required"
    assert "not on the asset register" in result["warning"]
    assert "_registered" not in result["details"]


async def test_the_same_ticket_confirmed_twice_in_a_session_is_saved_once(
    kb, tickets: FakeTickets, events
):
    """The audit found one request giving TKT-0001 and TKT-0002."""
    tools = make(kb, tickets, events)
    first_id = await propose(tools)
    agree(tools)
    first = await tools.dispatch("create_ticket", {"confirmation_id": first_id})
    second_id = await propose(tools)  # the model proposes the very same ticket again
    agree(tools)

    second = await tools.dispatch("create_ticket", {"confirmation_id": second_id})

    assert len(tickets.tickets) == 1
    assert second["ticket"] == first["ticket"] and second["already_saved"] is True
    assert "already_saved" not in first


async def test_the_model_cannot_set_fields_that_belong_to_workflows(
    kb, tickets: FakeTickets, events
):
    tools = make(kb, tickets, events)
    sneaky = {**TICKET, "chargeable_inr": 0, "plan_id": "PLN-0777", "session_id": "someone-else"}

    result = await tools.dispatch("create_ticket", sneaky)
    agree(tools)
    await tools.dispatch("create_ticket", {"confirmation_id": result["confirmation_id"]})

    assert result["details"] == TICKET
    stored = tickets.tickets[0]
    assert (stored.chargeable_inr, stored.session_id) == (None, "s1")
    assert stored.plan_id != "PLN-0777"  # the engine's own plan for this ticket
