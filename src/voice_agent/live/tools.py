"""Function declarations for the Live model and the dispatcher that executes them."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any, Protocol

from google.genai import types
from pydantic import BaseModel, Field, ValidationError, field_validator

from voice_agent.contracts import (
    DeviceFaultCreate,
    GroundedAnswer,
    KnowledgeBase,
    TicketCreate,
    TicketStore,
)
from voice_agent.live.confirmation import ConfirmationGate

logger = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]

_CONFIRM_FIRST = (
    "Nothing has been saved yet. Read these details back to the user in their language and "
    "ask if you should go ahead. When they clearly say yes, call this tool again with only "
    "the confirmation_id. If they want a change, call it again with the new details and no "
    "confirmation_id. If they say no, do not call it."
)
_NOT_CONFIRMED = (
    "Not saved: the user has not clearly said yes. Read the details back, ask them to say "
    "yes or press Confirm on the screen, wait for their answer, then call again with the "
    "confirmation_id."
)
TOOL_FAILED = "The tool failed. Tell the user it did not work and offer to try again."


class Answerer(Protocol):
    async def answer(
        self, question: str, *, language: str, session_id: str, as_of: date | None = None
    ) -> GroundedAnswer: ...


class _QuestionArgs(BaseModel):
    question: str = Field(min_length=1)
    as_of: date | None = None

    @field_validator("as_of", mode="before")
    @classmethod
    def _blank_means_today(cls, value: object) -> object:
        # The model sometimes sends "" for an argument it means to leave out. A date it
        # gets wrong is still rejected: answering for a day nobody asked about is worse.
        return None if isinstance(value, str) and not value.strip() else value


class _TipArgs(BaseModel):
    text: str = Field(min_length=1)


def _declaration(
    name: str, description: str, properties: dict[str, Any], required: list[str]
) -> types.FunctionDeclaration:
    return types.FunctionDeclaration(
        name=name,
        description=description,
        parameters_json_schema={
            "type": "object",
            "properties": properties,
            "required": required,
        },
        # Newer Live models default to NON_BLOCKING; the agent must wait for the verified
        # answer (or the created record) before it speaks.
        behavior=types.Behavior.BLOCKING,
    )


def _string(description: str) -> dict[str, str]:
    return {"type": "string", "description": description}


_CONFIRMATION_ID = (
    "Step 2 only: the confirmation_id from step 1. The saved details are used, so the "
    "other arguments are ignored."
)

FUNCTION_DECLARATIONS: list[types.FunctionDeclaration] = [
    _declaration(
        "answer_from_knowledge",
        "Look up a verified answer in the approved knowledge base. Call this for EVERY "
        "factual, product, pricing, scheme, policy or troubleshooting question. Returns "
        "{answered, answer, sources, reason}. If answered is false, say you do not know.",
        {
            "question": _string(
                "The user's question, translated into clear, self-contained English."
            ),
            "as_of": _string(
                "YYYY-MM-DD: the date the answer must be valid for, when the user asks about "
                "a date or period other than today. Omit for today."
            ),
        },
        ["question"],
    ),
    _declaration(
        "create_ticket",
        "Raise a support ticket, in two steps. Step 1: call with the details; nothing is "
        "saved, and the result has a confirmation_id and the details to read back. Step 2: "
        "after the user clearly says yes, call again with that confirmation_id.",
        {
            "confirmation_id": _string(_CONFIRMATION_ID),
            "summary": _string("One-line summary of the issue, in English."),
            "description": _string("Details of the issue, in English."),
            "customer": _string("Customer name or id, if the user gave one."),
            "priority": {
                "type": "string",
                "enum": ["low", "medium", "high"],
                "description": "Priority; use medium if the user did not say.",
            },
        },
        [],
    ),
    _declaration(
        "log_device_fault",
        "Log a device fault, in two steps. Step 1: call with the details; nothing is "
        "saved, and the result has a confirmation_id and the details to read back. Step 2: "
        "after the user clearly says yes, call again with that confirmation_id.",
        {
            "confirmation_id": _string(_CONFIRMATION_ID),
            "device_id": _string("Identifier of the faulty device."),
            "fault_code": _string("Fault or error code shown, if any."),
            "description": _string("What is wrong with the device, in English."),
            "location": _string("Where the device is, if the user said."),
        },
        [],
    ),
    _declaration(
        "capture_tip",
        "Save a tip the user wants to share as a draft knowledge entry for human review.",
        {"text": _string("The tip, in the user's own words.")},
        ["text"],
    ),
]


def live_tools() -> list[types.Tool]:
    return [types.Tool(function_declarations=FUNCTION_DECLARATIONS)]


class ToolDispatcher:
    """Runs the Live model's function calls and tells the browser what happened."""

    def __init__(
        self,
        kb: KnowledgeBase,
        tickets: TicketStore,
        answerer: Answerer,
        session_id: str,
        language: str,
        emit: Emit,
    ) -> None:
        self._kb = kb
        self._tickets = tickets
        self._answerer = answerer
        self._session_id = session_id
        self._language = language
        self._emit = emit
        self.confirmations = ConfirmationGate()
        # Writes that must finish even if the call that started them is cancelled.
        self._writes: set[asyncio.Task[dict[str, Any]]] = set()
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = {
            "answer_from_knowledge": self._answer_from_knowledge,
            "create_ticket": self._create_ticket,
            "log_device_fault": self._log_device_fault,
            "capture_tip": self._capture_tip,
        }

    async def dispatch(self, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
        """Execute one tool call. Never raises: failures become an error result."""
        await self._emit({"type": "tool", "name": name, "status": "started"})
        try:
            handler = self._handlers.get(name)
            if handler is None:
                return await self._failed(name, f"Unknown tool: {name}")
            result = await handler(dict(args or {}))
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
            )
            return await self._failed(name, f"Invalid arguments: {problems}")
        except Exception:
            # The result goes to the Live model, which may read it aloud, so the exception
            # text (it can name the cloud project or file paths) stays in the server log.
            logger.exception("tool %s failed", name)
            return await self._failed(name, TOOL_FAILED)
        await self._emit({"type": "tool", "name": name, "status": "done"})
        return result

    async def _failed(self, name: str, message: str) -> dict[str, Any]:
        await self._emit({"type": "tool", "name": name, "status": "failed"})
        return {"error": message}

    async def _answer_from_knowledge(self, args: dict[str, Any]) -> dict[str, Any]:
        asked = _QuestionArgs.model_validate(args)
        question = asked.question
        answer = await self._answerer.answer(
            question, language=self._language, session_id=self._session_id, as_of=asked.as_of
        )
        result = answer.model_dump(mode="json")
        if answer.answered:
            await self._emit({"type": "sources", "sources": result["sources"]})
        else:
            await self._emit({"type": "gap", "question": question})
        return result

    async def _create_ticket(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._confirmed_write("create_ticket", "ticket", TicketCreate, args)

    async def _log_device_fault(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._confirmed_write("log_device_fault", "fault", DeviceFaultCreate, args)

    async def _confirmed_write(
        self, tool: str, kind: str, model: type[BaseModel], args: dict[str, Any]
    ) -> dict[str, Any]:
        """Propose a write, or run one the user has confirmed (see live/confirmation.py)."""
        gate = self.confirmations
        proposal_id = str(args.pop("confirmation_id", None) or "").strip()
        if proposal_id:
            if (saved := gate.already_done(proposal_id)) is not None:
                return saved  # a repeated call never writes twice
            proposal, reason = gate.check(tool, proposal_id)
            if proposal is not None:
                await self._emit(
                    {"type": "confirm_done", "id": proposal.id, "outcome": "confirmed"}
                )
                return await self._finish_even_if_cancelled(self._write(kind, proposal))
            if reason in ("not_read_back", "no_clear_yes"):
                return {
                    "status": "not_confirmed",
                    "confirmation_id": proposal_id,
                    "instruction": _NOT_CONFIRMED,
                }
            if reason == "expired":
                await self._emit({"type": "confirm_done", "id": proposal_id, "outcome": "expired"})
            # An unknown or expired id: start again from the details in this call.

        data = model.model_validate({**args, "session_id": self._session_id})
        proposal = gate.propose(tool, data.model_dump(mode="json"))
        details = {
            key: value
            for key, value in proposal.args.items()
            if key != "session_id" and value not in (None, "")
        }
        await self._emit(
            {
                "type": "confirm",
                "id": proposal.id,
                "kind": kind,
                "details": details,
                "expires_in": int(gate.ttl),
            }
        )
        return {
            "status": "confirmation_required",
            "confirmation_id": proposal.id,
            "details": details,
            "instruction": _CONFIRM_FIRST,
        }

    async def _finish_even_if_cancelled(self, write: Any) -> dict[str, Any]:
        # The user can talk over the agent while a write runs, which cancels the tool
        # call. The record is being saved either way, so let the write finish and report
        # itself instead of leaving a record nobody was told about.
        task = asyncio.create_task(write)
        self._writes.add(task)
        task.add_done_callback(self._writes.discard)
        return await asyncio.shield(task)

    async def _write(self, kind: str, proposal: Any) -> dict[str, Any]:
        if kind == "ticket":
            ticket = await asyncio.to_thread(
                self._tickets.create_ticket, TicketCreate.model_validate(proposal.args)
            )
            record = ticket.model_dump(mode="json")
        else:
            fault = await asyncio.to_thread(
                self._tickets.log_fault, DeviceFaultCreate.model_validate(proposal.args)
            )
            record = fault.model_dump(mode="json")
        result = {"ok": True, kind: record}
        self.confirmations.remember(proposal.id, result)
        with contextlib.suppress(Exception):  # the browser may be gone by now
            await self._emit({"type": "action", "kind": kind, "record": record})
        return result

    async def _capture_tip(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _TipArgs.model_validate(args).text
        tip = await asyncio.to_thread(
            self._kb.capture_tip, text, language=self._language, session_id=self._session_id
        )
        return {"ok": True, "tip_id": tip.id, "status": "saved as a draft for review"}
