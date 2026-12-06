from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import FakeKB, FakeTickets

from voice_agent.contracts import GroundedAnswer, Source
from voice_agent.live import ToolDispatcher
from voice_agent.live.tools import FUNCTION_DECLARATIONS, TOOL_FAILED

SOURCE = Source(entry_id="returns-policy", title="Returns Policy", version="1.2.0", path="p.md")


class FakeAnswerer:
    def __init__(self, result: GroundedAnswer | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, str, str]] = []

    async def answer(self, question: str, *, language: str, session_id: str) -> GroundedAnswer:
        self.calls.append((question, language, session_id))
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


async def test_create_ticket_goes_through_the_store(kb, tickets: FakeTickets, events):
    result = await make(kb, tickets, events).dispatch(
        "create_ticket",
        {"summary": "Printer jam", "description": "Paper stuck", "priority": "high"},
    )

    assert len(tickets.tickets) == 1
    stored = tickets.tickets[0]
    assert (stored.summary, stored.priority, stored.session_id) == ("Printer jam", "high", "s1")
    assert result["ok"] is True and result["ticket"]["id"] == "TKT-0001"
    action = next(e for e in events if e["type"] == "action")
    assert action["kind"] == "ticket" and action["record"]["id"] == "TKT-0001"
    assert statuses(events) == ["started", "done"]
    json.dumps(result)


async def test_log_device_fault(kb, tickets: FakeTickets, events):
    result = await make(kb, tickets, events).dispatch(
        "log_device_fault",
        {
            "device_id": "POS-17",
            "fault_code": "E42",
            "description": "No power",
            "location": "Hubli",
        },
    )

    assert tickets.faults[0].device_id == "POS-17"
    assert result["fault"]["id"] == "FLT-0001"
    action = next(e for e in events if e["type"] == "action")
    assert action["kind"] == "fault" and action["record"]["fault_code"] == "E42"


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
