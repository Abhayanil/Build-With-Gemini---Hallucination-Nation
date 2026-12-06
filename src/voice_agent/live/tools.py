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
from voice_agent.live.confirmation import ConfirmationGate, Proposal
from voice_agent.workflows.catalog import MODEL_WORKFLOWS, WORKFLOWS
from voice_agent.workflows.engine import AWAITING, FINISHED, PENDING, REFUSED, PlanEngine
from voice_agent.workflows.entitlement import RETURN_REASONS
from voice_agent.workflows.slots import say_grouped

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
_INVALID_DETAILS = (
    "Nothing has been saved or proposed. A value did not match the records. If it has "
    "candidates, read the closest one back using its say_as form, in short groups, and ask "
    "if that is right; then call again with the corrected value. If there are no candidates, "
    "or it fails twice, ask the user to type it."
)
_PLAN_COLLECTING = (
    "Nothing has been saved. If invalid_slots is not empty, deal with its first item: read "
    "the closest candidate back using its say_as form and ask if that is right; with no "
    "candidates, or after two failures, ask the user to type it. Otherwise ask ONLY the "
    "first item in missing_slots, using its ask text in the user's language. Then call "
    "propose_plan again with the same plan_id and the new value."
)
_PLAN_READ_BACK = (
    "Nothing has been saved yet. Say the readback once, in the user's language, keeping the "
    "serial in its short groups, and ask if you should go ahead. When the user clearly says "
    "yes, call execute_plan with this plan_id. If they change anything, call propose_plan "
    "with the change and read back again. If they say no, call cancel_plan."
)
_PLAN_NOT_CONFIRMED = (
    "Nothing was done: the user has not clearly said yes to this plan. Say the readback "
    "again, ask them to say yes or press Confirm on the screen, wait for their answer, then "
    "call execute_plan again."
)
_PLAN_STALE = (
    "Nothing was done: this plan is not waiting for a yes (it changed, timed out or was "
    "cancelled). Call propose_plan again with the plan_id, then read the plan back."
)
_PLAN_DONE = (
    "Say the `say` text in the user's language. Mention at most two reference ids. Do not "
    "claim anything that `say` does not."
)
_PLAN_REFUSED = (
    "Nothing has been saved and this cannot be done as asked. Tell the user so and give "
    "the refused_reasons in their language, without softening them or adding to them. Do "
    "not promise an exception. If the user corrects a detail, call propose_plan again with "
    "the same plan_id. Otherwise offer what you can do instead, such as an engineer visit "
    "or a support ticket."
)
_PLAN_PENDING = (
    "Nothing has been done yet: this plan is waiting for a supervisor's approval. Say the "
    "`say` text in the user's language, including the reference. Do not say it is booked, "
    "ordered or approved. Do not call execute_plan for it again; the user can ask for its "
    "status later with the reference."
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


class _ProposeArgs(BaseModel):
    workflow: str
    slots: dict[str, Any] = Field(default_factory=dict)
    plan_id: str | None = None


class _PlanArgs(BaseModel):
    plan_id: str = Field(min_length=1)


class _StatusArgs(BaseModel):
    ref: str = Field(min_length=1)


# The arguments each write tool accepts from the model. Anything else it sends is dropped,
# so it cannot set fields that only a workflow may set (a plan id, a charge).
_WRITE_FIELDS = {
    "create_ticket": ("summary", "description", "customer", "priority"),
    "log_device_fault": ("device_id", "fault_code", "description", "location"),
}
_WORKFLOW_OF_KIND = {"ticket": "ticket", "fault": "fault"}
EXECUTE_PLAN = "execute_plan"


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
        "{answered, answer, sources, reason, failed}. If answered is false, say you do not know; "
        "if failed is true, say you could not check just now.",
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
            "device_id": _string(
                "Serial number of the faulty device, as heard, for example P12-483901."
            ),
            "fault_code": _string("Fault or error code shown, if any, for example E-204."),
            "description": _string("What is wrong with the device, in English."),
            "location": _string("Where the device is, if the user said."),
        },
        [],
    ),
    _declaration(
        "propose_plan",
        "Plan a multi-step job: an engineer visit for a faulty device, sending a device "
        "back for a replacement or refund, or an order of consumables. Saves nothing. Call "
        "it as soon as the user asks, with whatever you know; call it again with the same "
        "plan_id as you learn more. Returns {plan_id, status, missing_slots, "
        "invalid_slots, steps, readback, refused_reasons}. When status is "
        "awaiting_confirmation, read the readback to the user. Eligibility, prices and "
        "totals come only from the result: never send or state your own.",
        {
            "workflow": {
                "type": "string",
                "enum": list(MODEL_WORKFLOWS),
                "description": "fault_to_visit: log the fault, raise a ticket, reserve the "
                "part, book an engineer and message the clinic. rma: return a device that "
                "was dead on arrival, is faulty or is not wanted, for a replacement or a "
                "refund, with a courier pickup. consumables_reorder: order electrodes, "
                "paper rolls, cables and other parts for a clinic.",
            },
            "plan_id": _string("The plan_id from an earlier propose_plan call, to add to it."),
            "slots": {
                "type": "object",
                "description": "What you know so far. Send only what the user has said, "
                "and only the slots of the chosen workflow.",
                "properties": {
                    "serial": _string(
                        "Device serial number, as heard, e.g. P12-483901. For "
                        "consumables_reorder it identifies the clinic."
                    ),
                    "fault_code": _string(
                        "fault_to_visit: fault code shown on the device, e.g. E-204."
                    ),
                    "symptom": _string("fault_to_visit: what is wrong, in English."),
                    "part": _string(
                        "fault_to_visit: part number to fit, only if the user names one."
                    ),
                    "preferred_window": _string(
                        "fault_to_visit: when the user wants the visit: today, tomorrow, a "
                        "date as YYYY-MM-DD, and/or morning or afternoon."
                    ),
                    "customer_consent": {
                        "type": "boolean",
                        "description": "fault_to_visit: true only after the user says the "
                        "customer agrees to pay the charges you told them.",
                    },
                    "reason": {
                        "type": "string",
                        "enum": list(RETURN_REASONS),
                        "description": "rma: doa if it did not work on delivery, faulty if "
                        "it stopped working later, unwanted if it works but the customer "
                        "does not want it.",
                    },
                    "box_and_accessories_kept": {
                        "type": "boolean",
                        "description": "rma: whether the customer still has the original "
                        "box and all accessories. Send only what the user said.",
                    },
                    "sealed_box": {
                        "type": "boolean",
                        "description": "rma: true if the device is unused and still in its "
                        "sealed box, false if it was opened. Send only what the user said.",
                    },
                    "pickup_window": _string(
                        "rma: when the user wants the courier pickup: tomorrow, a date as "
                        "YYYY-MM-DD, and/or morning or afternoon."
                    ),
                    "clinic_id": _string(
                        "consumables_reorder: the clinic's name or id, e.g. Sharma Clinic "
                        "or CLN-001."
                    ),
                    "items": {
                        "type": "array",
                        "description": "consumables_reorder: every item wanted. Send the "
                        "whole list each time; it replaces the earlier list.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "part_number": _string("Part number, e.g. EL-50 or TP-80."),
                                "qty": {"type": "integer", "description": "How many."},
                            },
                            "required": ["part_number", "qty"],
                        },
                    },
                    "delivery_address": _string(
                        "consumables_reorder: only if the user gives an address other than "
                        "the clinic's own."
                    ),
                },
            },
        },
        ["workflow"],
    ),
    _declaration(
        "execute_plan",
        "Carry out a plan. Call it only after you read the plan back and the user clearly "
        "said yes. Returns {status, results, say}; speak `say`. Status pending_approval "
        "means nothing was done yet: a supervisor must approve it first.",
        {"plan_id": _string("The plan_id from propose_plan.")},
        ["plan_id"],
    ),
    _declaration(
        "cancel_plan",
        "Drop a plan the user no longer wants. Only before execute_plan.",
        {"plan_id": _string("The plan_id from propose_plan.")},
        ["plan_id"],
    ),
    _declaration(
        "get_status",
        "Look up the status of a ticket, fault, visit, reservation, return, pickup, order "
        "or plan by its id.",
        {"ref": _string("The id, for example TKT-0042, VIS-0011, RMA-0003 or PLN-0031.")},
        ["ref"],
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
        plans: PlanEngine | None = None,
    ) -> None:
        self._kb = kb
        self._tickets = tickets
        # Every write goes through the plan engine (idempotency keys, audit log). Without
        # one, the session gets its own with workflow records kept in memory.
        self._plans = plans or PlanEngine.in_memory(tickets)
        self._open_plan: str | None = None  # the plan this session is still filling in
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
            "propose_plan": self._propose_plan,
            "execute_plan": self._execute_plan,
            "cancel_plan": self._cancel_plan,
            "get_status": self._get_status,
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
        elif answer.failed:
            await self._emit({"type": "lookup_failed", "question": question})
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

        given = {key: args[key] for key in _WRITE_FIELDS[tool] if key in args}
        data = model.model_validate({**given, "session_id": self._session_id})
        # Check what was heard against the records before anything is proposed: a serial
        # or fault code that matches nothing is sent back with the closest matches.
        checked = await asyncio.to_thread(
            self._plans.check_single,
            _WORKFLOW_OF_KIND[kind],
            data.model_dump(mode="json"),
            self._session_id,
        )
        if checked.invalid:
            return {
                "status": "invalid_details",
                "invalid_slots": checked.invalid,
                "instruction": _INVALID_DETAILS,
            }
        proposal = gate.propose(tool, checked.slots)
        details = {
            key: value
            for key, value in proposal.args.items()
            if key != "session_id" and not key.startswith("_") and value not in (None, "")
        }
        card: dict[str, Any] = {
            "type": "confirm",
            "id": proposal.id,
            "kind": kind,
            "details": details,
            "expires_in": int(gate.ttl),
        }
        result: dict[str, Any] = {
            "status": "confirmation_required",
            "confirmation_id": proposal.id,
            "details": details,
            "instruction": _CONFIRM_FIRST,
        }
        # Codes are read back in short groups ("P12, 48, 39, 01"), never as one long number.
        say_as = {
            key: say_grouped(str(details[key]))
            for key in ("device_id", "fault_code")
            if key in details
        }
        if say_as:
            card["say_as"] = result["say_as"] = say_as
        if proposal.args.get("_registered") is False:
            result["warning"] = (
                "This serial is not on the asset register. Say so in the read-back and "
                "ask the user to check it."
            )
        await self._emit(card)
        return result

    async def _finish_even_if_cancelled(self, write: Any) -> dict[str, Any]:
        # The user can talk over the agent while a write runs, which cancels the tool
        # call. The record is being saved either way, so let the write finish and report
        # itself instead of leaving a record nobody was told about.
        task = asyncio.create_task(write)
        self._writes.add(task)
        task.add_done_callback(self._writes.discard)
        return await asyncio.shield(task)

    async def _write(self, kind: str, proposal: Any) -> dict[str, Any]:
        saved = await asyncio.to_thread(
            self._plans.run_single, _WORKFLOW_OF_KIND[kind], proposal.args, self._session_id
        )
        record = saved["record"]
        result = {"ok": True, kind: record}
        if saved.get("duplicate"):
            # The same details were already saved in this session: no second record.
            result["already_saved"] = True
        self.confirmations.remember(proposal.id, result)
        with contextlib.suppress(Exception):  # the browser may be gone by now
            await self._emit({"type": "action", "kind": kind, "record": record})
        return result

    # -- plans (multi-step workflows) ---------------------------------------

    async def _propose_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        """Start or extend a plan. When it is complete, open it for the user's yes."""
        call = _ProposeArgs.model_validate(args)
        if call.workflow not in MODEL_WORKFLOWS:
            raise ValueError(f"unknown workflow {call.workflow!r}")
        # The model sometimes drops the plan_id on a follow-up call; carry on with the
        # plan this session is still filling in rather than starting an empty one.
        view = await asyncio.to_thread(
            self._plans.propose,
            call.workflow,
            call.slots,
            session_id=self._session_id,
            plan_id=call.plan_id or self._open_plan,
        )
        card = view.pop("card", None)
        plan_hash = view.pop("hash", None)
        if view["status"] in FINISHED:
            return {**view, "instruction": _PLAN_DONE}
        if view["status"] == PENDING:
            return {**view, "instruction": _PLAN_PENDING}
        self._open_plan = view["plan_id"]
        if view["status"] == REFUSED:
            await self._withdraw_plan_proposal(view["plan_id"])
            await self._emit(
                {
                    "type": "plan_refused",
                    "plan_id": view["plan_id"],
                    "workflow": call.workflow,
                    "reasons": view["refused_reasons"],
                    "sources": view["sources"],
                }
            )
            return {**view, "instruction": _PLAN_REFUSED}
        if view["status"] != AWAITING:
            await self._withdraw_plan_proposal(view["plan_id"])
            return {**view, "instruction": _PLAN_COLLECTING}
        gate = self.confirmations
        wanted = {"plan_id": view["plan_id"], "hash": plan_hash}
        open_now = gate.open_for(EXECUTE_PLAN)
        if open_now is None or open_now.args != wanted:
            # A new or changed plan: any earlier yes was for something else, so it needs
            # its own read-back and its own yes.
            proposal = gate.propose(EXECUTE_PLAN, wanted)
            await self._emit(
                {
                    "type": "confirm",
                    "id": proposal.id,
                    "kind": call.workflow,
                    "details": card,
                    "expires_in": int(gate.ttl),
                }
            )
        return {**view, "instruction": _PLAN_READ_BACK}

    async def _withdraw_plan_proposal(self, plan_id: str) -> None:
        """A plan that went back to collecting can no longer be confirmed as it was."""
        open_now = self.confirmations.open_for(EXECUTE_PLAN)
        if open_now is not None and open_now.args.get("plan_id") == plan_id:
            self.confirmations.withdraw(open_now.id)
            await self._emit({"type": "confirm_done", "id": open_now.id, "outcome": "replaced"})

    async def _execute_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        """Run a plan, but only if the gate saw the user agree to exactly this plan."""
        plan_id = _PlanArgs.model_validate(args).plan_id.strip().upper()
        plan = await asyncio.to_thread(self._plans.get, plan_id)
        if plan is None or plan.get("session_id") != self._session_id:
            raise ValueError(f"unknown plan {plan_id}")
        if plan["status"] in FINISHED:
            # A repeated call never runs the steps twice: it gets the stored outcome.
            return {**self._plans.outcome(plan), "instruction": _PLAN_DONE}
        if plan["status"] == PENDING:
            # Already confirmed and with an approver. Nothing here can make it run.
            return {**self._plans.outcome(plan), "instruction": _PLAN_PENDING}
        gate = self.confirmations
        pending = gate.pending
        expected = {"plan_id": plan_id, "hash": plan.get("hash")}
        if pending is None or pending.tool != EXECUTE_PLAN or pending.args != expected:
            return _refused(plan_id, _PLAN_STALE)
        proposal, reason = gate.check(EXECUTE_PLAN, pending.id)
        if proposal is None:
            if reason == "expired":
                await self._emit({"type": "confirm_done", "id": pending.id, "outcome": "expired"})
                return _refused(plan_id, _PLAN_STALE)
            return _refused(plan_id, _PLAN_NOT_CONFIRMED, readback=plan.get("readback", ""))
        await self._emit({"type": "confirm_done", "id": proposal.id, "outcome": "confirmed"})
        return await self._finish_even_if_cancelled(self._run_plan(plan_id, proposal))

    async def _run_plan(self, plan_id: str, proposal: Proposal) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        sent: list[Any] = []

        def on_step(event: dict[str, Any]) -> None:
            # Called on the engine's worker thread; hand each step to the event loop so
            # the browser sees progress while the plan runs.
            sent.append(
                asyncio.run_coroutine_threadsafe(
                    self._emit_quietly({"type": "plan_step", **event}), loop
                )
            )

        confirmation = "button" if proposal.approved else proposal.heard.strip()
        outcome = await asyncio.to_thread(
            self._plans.execute, plan_id, confirmation=confirmation, on_step=on_step
        )
        self._open_plan = None
        await asyncio.gather(*(asyncio.wrap_future(future) for future in sent))
        plan = await asyncio.to_thread(self._plans.get, plan_id) or {}
        record = {
            **outcome,
            "id": plan_id,
            "workflow": plan.get("workflow"),
            "title": WORKFLOWS[plan["workflow"]].name.replace("_", " ") if plan else "",
            "created_at": plan.get("finished_at") or plan.get("confirmed_at"),
        }
        waiting = outcome["status"] == PENDING
        if waiting:
            record["approval"] = {
                key: (plan.get("approval") or {}).get(key)
                for key in ("reason", "approver_role", "requested_at")
            }
        await self._emit_quietly({"type": "action", "kind": "plan", "record": record})
        return {**outcome, "instruction": _PLAN_PENDING if waiting else _PLAN_DONE}

    async def _emit_quietly(self, event: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):  # the browser may be gone by now
            await self._emit(event)

    async def _cancel_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        plan_id = _PlanArgs.model_validate(args).plan_id.strip().upper()
        try:
            result = await asyncio.to_thread(
                self._plans.cancel, plan_id, session_id=self._session_id
            )
        except LookupError:
            raise ValueError(f"unknown plan {plan_id}") from None
        open_now = self.confirmations.open_for(EXECUTE_PLAN)
        if open_now is not None and open_now.args.get("plan_id") == plan_id:
            self.confirmations.withdraw(open_now.id)
            await self._emit({"type": "confirm_done", "id": open_now.id, "outcome": "declined"})
        if self._open_plan == plan_id:
            self._open_plan = None
        return result

    async def _get_status(self, args: dict[str, Any]) -> dict[str, Any]:
        ref = _StatusArgs.model_validate(args).ref
        found = await asyncio.to_thread(self._plans.status, ref)
        return found or {"ref": ref, "status": "not_found", "summary": "No record has that id."}

    async def _capture_tip(self, args: dict[str, Any]) -> dict[str, Any]:
        text = _TipArgs.model_validate(args).text
        tip = await asyncio.to_thread(
            self._kb.capture_tip, text, language=self._language, session_id=self._session_id
        )
        return {"ok": True, "tip_id": tip.id, "status": "saved as a draft for review"}


def _refused(plan_id: str, instruction: str, **extra: Any) -> dict[str, Any]:
    return {"plan_id": plan_id, "status": "not_confirmed", "instruction": instruction, **extra}
