"""Function declarations for the Live model and the dispatcher that executes them."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from google.genai import types
from pydantic import BaseModel, Field, ValidationError

from voice_agent.contracts import (
    DeviceFaultCreate,
    GroundedAnswer,
    KnowledgeBase,
    TicketCreate,
    TicketStore,
)

logger = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]

TOOL_FAILED = "The tool failed. Tell the user it did not work and offer to try again."


class Answerer(Protocol):
    async def answer(self, question: str, *, language: str, session_id: str) -> GroundedAnswer: ...


class _QuestionArgs(BaseModel):
    question: str = Field(min_length=1)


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


FUNCTION_DECLARATIONS: list[types.FunctionDeclaration] = [
    _declaration(
        "answer_from_knowledge",
        "Look up a verified answer in the approved knowledge base. Call this for EVERY "
        "factual, product, pricing, scheme, policy or troubleshooting question. Returns "
        "{answered, answer, sources, reason}. If answered is false, say you do not know.",
        {
            "question": _string(
                "The user's question, translated into clear, self-contained English."
            )
        },
        ["question"],
    ),
    _declaration(
        "create_ticket",
        "Raise a support ticket. Call ONLY after reading the details back to the user and "
        "hearing an explicit yes.",
        {
            "summary": _string("One-line summary of the issue, in English."),
            "description": _string("Details of the issue, in English."),
            "customer": _string("Customer name or id, if the user gave one."),
            "priority": {
                "type": "string",
                "enum": ["low", "medium", "high"],
                "description": "Priority; use medium if the user did not say.",
            },
        },
        ["summary"],
    ),
    _declaration(
        "log_device_fault",
        "Log a device fault. Call ONLY after reading the details back to the user and "
        "hearing an explicit yes.",
        {
            "device_id": _string("Identifier of the faulty device."),
            "fault_code": _string("Fault or error code shown, if any."),
            "description": _string("What is wrong with the device, in English."),
            "location": _string("Where the device is, if the user said."),
        },
        ["device_id", "description"],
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
        question = _QuestionArgs.model_validate(args).question
        answer = await self._answerer.answer(
            question, language=self._language, session_id=self._session_id
        )
        result = answer.model_dump(mode="json")
        if answer.answered:
            await self._emit({"type": "sources", "sources": result["sources"]})
        else:
            await self._emit({"type": "gap", "question": question})
        return result

    async def _create_ticket(self, args: dict[str, Any]) -> dict[str, Any]:
        data = TicketCreate.model_validate({**args, "session_id": self._session_id})
        ticket = await asyncio.to_thread(self._tickets.create_ticket, data)
        record = ticket.model_dump(mode="json")
        await self._emit({"type": "action", "kind": "ticket", "record": record})
        return {"ok": True, "ticket": record}

    async def _log_device_fault(self, args: dict[str, Any]) -> dict[str, Any]:
        data = DeviceFaultCreate.model_validate({**args, "session_id": self._session_id})
        fault = await asyncio.to_thread(self._tickets.log_fault, data)
        record = fault.model_dump(mode="json")
        await self._emit({"type": "action", "kind": "fault", "record": record})
        return {"ok": True, "fault": record}

    async def _capture_tip(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _TipArgs.model_validate(args).text
        tip = await asyncio.to_thread(
            self._kb.capture_tip, text, language=self._language, session_id=self._session_id
        )
        return {"ok": True, "tip_id": tip.id, "status": "saved as a draft for review"}
