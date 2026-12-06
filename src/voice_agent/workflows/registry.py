"""The workflows the engine can run: what each needs, its steps, and how to undo them.

A workflow has two halves, both plain Python:

- `prepare` turns the slots collected so far into a plan: what is still missing, what was
  misheard, the steps that would run, what the customer is entitled to, and the one
  sentence the agent reads back. It writes nothing.
- its steps do the writes, one record each. A step may have an `undo`, which the engine
  calls if a later critical step fails.

This module holds the shared pieces, `fault_to_visit` (log the fault, raise a ticket,
reserve the part, book an engineer, tell the clinic) and the two single-record workflows
the agent has always had, `ticket` and `fault`. Returns are in rma.py and consumable
orders in reorder.py; catalog.py lists every workflow.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel, Field

from voice_agent.contracts import DeviceFaultCreate, Priority, TicketCreate, TicketStore
from voice_agent.workflows.backends import DEFAULT_HORIZON_DAYS, OpsBackends, Slot
from voice_agent.workflows.entitlement import (
    DEVICE,
    Asset,
    Entitlement,
    check_entitlement,
    rupees,
)
from voice_agent.workflows.facts import FactBook, SourceRef, compact
from voice_agent.workflows.slots import (
    SERIAL_HINT,
    WINDOW_HINT,
    check_fault_code,
    check_serial,
    parse_window,
    say_grouped,
)

READBACK_MAX_WORDS = 45
# A plan that needs sign-off says so in one more sentence (engine.APPROVAL_NOTE), so a
# workflow whose plans can need sign-off keeps its own read-back this much shorter.
READBACK_ROOM_FOR_APPROVAL = 6
SAY_MAX_WORDS = 35
SUPPORT_PHONE = "1800-555-0142"  # the support line given in the warranty policy entry


class StepFailed(Exception):
    """A step that cannot succeed as asked (no slot free, say). Retrying will not help.

    The message is written here, in plain English, and is safe to speak and to store.
    """


@dataclass
class Deps:
    """What prepare and the steps may use."""

    tickets: TicketStore
    ops: OpsBackends
    facts: FactBook


class PlannedStep(BaseModel):
    name: str
    summary: str
    chargeable: bool = False


class Prepared(BaseModel):
    """The result of `prepare`: a plan ready to confirm, or what is still needed."""

    slots: dict[str, Any] = Field(description="Checked values, written the standard way")
    missing: list[dict[str, Any]] = Field(default_factory=list)
    invalid: list[dict[str, Any]] = Field(default_factory=list)
    steps: list[PlannedStep] = Field(default_factory=list)
    entitlement: Entitlement | None = None
    eligibility: dict[str, Any] | None = Field(
        default=None, description="For a return: what the policy allows and why"
    )
    refused: list[str] = Field(
        default_factory=list,
        description="Why the request cannot be done as asked. Not empty means no plan.",
    )
    readback: str = ""
    sources: list[SourceRef] = Field(default_factory=list)
    card: dict[str, Any] = Field(default_factory=dict, description="For the browser")

    @property
    def ready(self) -> bool:
        return not self.missing and not self.invalid and not self.refused


@dataclass
class StepContext:
    plan_id: str
    session_id: str | None
    slots: dict[str, Any]
    today: date
    deps: Deps
    refs: dict[str, str]  # step name -> the id of the record it made


StepResult = dict[str, Any]  # {"ref": "TKT-0001", "detail": "...", "degraded": bool}


@dataclass
class StepDef:
    run: Callable[[StepContext], StepResult]
    # critical: if it fails, everything done so far is undone and the plan fails.
    # Otherwise the plan carries on and ends "partial".
    critical: bool = True
    undo: Callable[[StepContext, str], None] | None = None


@dataclass
class Workflow:
    name: str
    prepare: Callable[[dict[str, Any], Deps, date, str | None], Prepared]
    steps: dict[str, StepDef]
    summarise: Callable[[dict[str, Any], list[dict[str, Any]], str], str]
    # Slot names the model may fill; anything else it sends is dropped.
    slot_names: tuple[str, ...] = field(default_factory=tuple)
    # The slots a customer's consent to pay is about. If one changes, consent is asked again.
    consent_covers: tuple[str, ...] = field(default_factory=tuple)


def missing(name: str, ask: str, repeat_style: str = "plain") -> dict[str, Any]:
    return {"name": name, "ask": ask, "repeat_style": repeat_style}


def invalid(
    name: str, heard: Any, candidates: list[str], hint: str = "", *, codes: bool = True
) -> dict[str, Any]:
    """A slot that did not match the records, with the closest records and how to say them.

    `codes` false is for candidates that are names, which are said as they are written.
    """
    item: dict[str, Any] = {"name": name, "heard": str(heard), "candidates": candidates}
    item["say_as"] = [say_grouped(c) if codes else c for c in candidates]
    if hint:
        item["hint"] = hint
    return item


def limit_words(text: str, most: int) -> str:
    words = text.split()
    return text if len(words) <= most else " ".join(words[:most]).rstrip(",;:") + "."


def first_that_fits(candidates: list[str], most: int) -> str:
    """The first wording within the word limit; the last one, cut short, if none is."""
    for text in candidates:
        if len(text.split()) <= most:
            return text
    return limit_words(candidates[-1], most)


def check_window(raw: dict[str, Any], name: str, out: Prepared, today: date) -> None:
    """Keep a preferred day or half-day if it can be read; otherwise mark it invalid."""
    if not raw.get(name):
        return
    if parse_window(str(raw[name]), today=today) is None:
        out.invalid.append(invalid(name, raw[name], WINDOW_HINT))
    else:
        out.slots[name] = str(raw[name])


def registered_asset(raw: dict[str, Any], deps: Deps, out: Prepared, ask: str) -> Asset | None:
    """The device a serial names, if it is on the register. Fills `out` either way."""
    if not raw.get("serial"):
        out.missing.append(missing("serial", ask, "digits_grouped"))
        return None
    check = check_serial(str(raw["serial"]), deps.ops.serials(), must_be_registered=True)
    if not check.ok:
        out.invalid.append(invalid("serial", raw["serial"], check.candidates, SERIAL_HINT))
        return None
    out.slots["serial"] = check.value
    return deps.ops.asset(check.value or "")


# --------------------------------------------------------------------------
# fault_to_visit
# --------------------------------------------------------------------------


def _visit_deadline(entitlement: Entitlement, today: date) -> date:
    """The last day a visit may be booked for: the plan's response time, if it has one."""
    if entitlement.response_hours is not None:
        return today + timedelta(days=max(1, -(-entitlement.response_hours // 24)))
    if entitlement.response_working_days is not None:
        day, left = today, entitlement.response_working_days
        while left:
            day += timedelta(days=1)
            left -= day.weekday() != 6
        return day
    return today + timedelta(days=DEFAULT_HORIZON_DAYS)


def _priority(fault_facts: dict[str, Any], entitlement: Entitlement) -> Priority:
    """The priority the fault's own entry asks for; else from the promised response time."""
    if fault_facts.get("ticket_priority") in set(Priority):
        return Priority(fault_facts["ticket_priority"])
    hours = entitlement.response_hours
    if hours is not None and hours <= 24:
        return Priority.HIGH
    return Priority.MEDIUM if hours is not None and hours <= 48 else Priority.LOW


def _visit_slots(slots: dict[str, Any], deps: Deps, today: date) -> list[Slot]:
    wanted = (
        parse_window(slots["preferred_window"], today=today)
        if slots.get("preferred_window")
        else None
    )
    deadline = date.fromisoformat(slots["_deadline"])
    return deps.ops.free_slots(slots["_region"], today=today, deadline=deadline, wanted=wanted)


def _prepare_visit(
    raw: dict[str, Any], deps: Deps, today: date, session_id: str | None
) -> Prepared:
    out = Prepared(slots={})
    slots = out.slots
    asset = registered_asset(raw, deps, out, "What is the serial number of the device?")

    codes = deps.facts.fault_codes(today)
    fault_facts: dict[str, Any] = {}
    if raw.get("fault_code"):
        check = check_fault_code(str(raw["fault_code"]), list(codes))
        if check.ok:
            slots["fault_code"] = check.value
            fault_facts = codes[check.value or ""].facts
            out.sources.append(codes[check.value or ""].source)
        else:
            out.invalid.append(invalid("fault_code", raw["fault_code"], check.candidates))

    if str(raw.get("symptom") or "").strip():
        slots["symptom"] = str(raw["symptom"]).strip()
    else:
        out.missing.append(missing("symptom", "What is wrong with the device?"))

    parts = deps.facts.parts(today)
    part = raw.get("part") or fault_facts.get("replacement_part")
    if part:
        known = {compact(number): number for number in parts}
        if compact(str(part)) in known:
            slots["part"] = known[compact(str(part))]
        else:
            out.invalid.append(invalid("part", part, sorted(parts)))

    check_window(raw, "preferred_window", out, today)
    if raw.get("customer_consent") is True:
        slots["customer_consent"] = True
    if asset is None or not out.ready:
        return out

    clinic = deps.ops.clinic(asset.clinic_id)
    if clinic is None:
        raise StepFailed(f"no clinic is on record for {asset.serial}")
    component = DEVICE
    if "part" in slots:
        record, _ = parts[slots["part"]]
        component = str(record.facts.get(f"component_{slots['part']}", DEVICE))
    entitlement = check_entitlement(
        asset, deps.facts, today=today, component=component, part=slots.get("part")
    )
    out.entitlement = entitlement
    out.sources = list({s.cite: s for s in [*out.sources, *entitlement.sources]}.values())

    costs_money = entitlement.chargeable_inr > 0 or entitlement.labour_quote_needed
    if costs_money and not slots.get("customer_consent"):
        why = "; ".join(entitlement.reasons)
        out.missing.append(
            missing(
                "customer_consent", f"This visit is chargeable: {why}. Does the customer agree?"
            )
        )
        return out

    # Values worked out here and needed again by the steps. The leading underscore marks
    # them as derived: the model cannot set them.
    priority = _priority(fault_facts, entitlement)
    slots.update(
        _clinic=clinic.name,
        _phone=clinic.phone,
        _region=clinic.region,
        _priority=priority.value,
        _deadline=_visit_deadline(entitlement, today).isoformat(),
        _chargeable_inr=entitlement.chargeable_inr,
        _reasons=entitlement.reasons,
    )
    free = _visit_slots(slots, deps, today)
    out.steps = _visit_steps(slots, entitlement, free, parts)
    out.readback = _visit_readback(slots, out.steps, entitlement)
    out.card = _visit_card(slots, out, free)
    return out


def _visit_steps(
    slots: dict[str, Any], entitlement: Entitlement, free: list[Slot], parts: dict[str, Any]
) -> list[PlannedStep]:
    code = slots.get("fault_code")
    steps = [
        PlannedStep(name="log_fault", summary=f"log fault {code}" if code else "log the fault"),
        PlannedStep(name="check_entitlement", summary="check warranty and service plan"),
        PlannedStep(name="create_ticket", summary=f"raise a {slots['_priority']} priority ticket"),
    ]
    if part := slots.get("part"):
        name = parts[part][0].facts.get(f"name_{part}", "part")
        steps.append(
            PlannedStep(
                name="reserve_part",
                summary=f"reserve {name} {part}",
                chargeable=not entitlement.part_covered,
            )
        )
    visit = (
        f"book an engineer for {free[0].spoken}"
        if free
        else "ask the dispatch desk to schedule the visit, as no engineer slot is free in time"
    )
    steps.append(PlannedStep(name="book_visit", summary=visit))
    steps.append(PlannedStep(name="notify_clinic", summary="message the clinic"))
    return steps


def _visit_readback(
    slots: dict[str, Any], steps: list[PlannedStep], entitlement: Entitlement
) -> str:
    said = [step.summary for step in steps if step.name != "check_entitlement"]
    actions = ", ".join(said[:-1]) + ", and " + said[-1]
    opening = f"For {say_grouped(slots['serial'])} at {slots['_clinic']}: I will {actions}."
    if entitlement.chargeable_inr or entitlement.labour_quote_needed:
        cost = f"Chargeable: {rupees(entitlement.chargeable_inr)}"
        cost += " plus labour." if entitlement.labour_quote_needed else "."
    else:
        cost = "There is no charge."
    # The reason is worth saying if there is room; the cost always is.
    with_reason = (
        f"{opening} {cost} Reason: {entitlement.reasons[0]}." if entitlement.reasons else ""
    )
    if with_reason and len(with_reason.split()) <= READBACK_MAX_WORDS:
        return with_reason
    return limit_words(f"{opening} {cost}", READBACK_MAX_WORDS)


def _visit_card(slots: dict[str, Any], out: Prepared, free: list[Slot]) -> dict[str, Any]:
    entitlement = out.entitlement
    assert entitlement is not None
    fields = [
        {"label": "Device", "value": slots["serial"], "say_as": say_grouped(slots["serial"])},
        {"label": "Clinic", "value": slots["_clinic"]},
        {"label": "Problem", "value": slots["symptom"]},
    ]
    if slots.get("fault_code"):
        fields.insert(2, {"label": "Fault code", "value": slots["fault_code"]})
    fields.append(
        {"label": "Visit", "value": free[0].spoken if free else "Dispatch desk to schedule"}
    )
    return {
        "title": f"Engineer visit for {slots['serial']}",
        "fields": fields,
        "steps": [step.model_dump() for step in out.steps],
        "charges": [charge.model_dump() for charge in entitlement.charges],
        "chargeable_inr": entitlement.chargeable_inr,
        "labour_quote_needed": entitlement.labour_quote_needed,
        "reasons": entitlement.reasons,
        "sources": [source.model_dump() for source in out.sources],
        "readback": out.readback,
    }


def _log_fault(ctx: StepContext) -> StepResult:
    slots = ctx.slots
    fault = ctx.deps.tickets.log_fault(
        DeviceFaultCreate(
            device_id=slots.get("serial") or slots["device_id"],
            fault_code=slots.get("fault_code"),
            description=slots.get("symptom") or slots["description"],
            location=slots.get("_clinic") or slots.get("location"),
            session_id=ctx.session_id,
        )
    )
    return {"ref": fault.id, "record": fault.model_dump(mode="json")}


def _check_entitlement(ctx: StepContext) -> StepResult:
    """Read-only. Run again at execution so the audit log shows the terms that applied."""
    asset = ctx.deps.ops.asset(ctx.slots["serial"])
    if asset is None:
        raise StepFailed(f"{ctx.slots['serial']} is no longer on the asset register")
    part = ctx.slots.get("part")
    component = DEVICE
    if part and (priced := ctx.deps.facts.parts(ctx.today).get(part)):
        component = str(priced[0].facts.get(f"component_{part}", DEVICE))
    result = check_entitlement(
        asset, ctx.deps.facts, today=ctx.today, component=component, part=part
    )
    charge = (
        f"chargeable: {rupees(result.chargeable_inr)}" if result.chargeable_inr else "no charge"
    )
    return {
        "detail": charge + (" plus labour" if result.labour_quote_needed else ""),
        "reasons": result.reasons,
        "kb_sources": [source.cite for source in result.sources],
    }


def _create_visit_ticket(ctx: StepContext) -> StepResult:
    slots = ctx.slots
    code = slots.get("fault_code")
    ticket = ctx.deps.tickets.create_ticket(
        TicketCreate(
            summary=f"{code or 'Fault'} on {slots['serial']}: {slots['symptom']}"[:120],
            description="; ".join(slots.get("_reasons", [])),
            customer=slots["_clinic"],
            priority=Priority(slots["_priority"]),
            session_id=ctx.session_id,
            asset_serial=slots["serial"],
            fault_id=ctx.refs.get("log_fault"),
            plan_id=ctx.plan_id,
            chargeable_inr=slots.get("_chargeable_inr"),
        )
    )
    return {"ref": ticket.id}


def cancel_ticket(ctx: StepContext, ticket_id: str) -> None:
    # A ticket is cancelled with the reason, never deleted: the attempt stays on record.
    ctx.deps.tickets.update_ticket(
        ticket_id, status="cancelled", note=f"Cancelled: plan {ctx.plan_id} could not be completed."
    )


def _reserve_part(ctx: StepContext) -> StepResult:
    record = ctx.deps.ops.reserve_part(
        ctx.slots["part"],
        ctx.refs["create_ticket"],
        near=ctx.slots["_region"],
        plan_id=ctx.plan_id,
    )
    if record["status"] == "backorder":
        detail = f"{ctx.slots['part']} is out of stock at every depot and is on backorder"
        return {"ref": record["id"], "detail": detail, "degraded": True}
    return {"ref": record["id"], "detail": f"held at the {record['depot']} depot"}


def _book_visit(ctx: StepContext) -> StepResult:
    free = _visit_slots(ctx.slots, ctx.deps, ctx.today)
    visit = ctx.deps.ops.book_visit(ctx.refs["create_ticket"], free)
    if visit is None:
        deadline = date.fromisoformat(ctx.slots["_deadline"])
        raise StepFailed(f"no engineer slot is free by {deadline.day} {deadline:%B}")
    return {"ref": visit["id"], "detail": visit["window"]}


def _notify_clinic(ctx: StepContext) -> StepResult:
    booked = "book_visit" in ctx.refs
    message = ctx.deps.ops.queue_message(
        ctx.slots["_phone"],
        "visit_booked" if booked else "visit_time_to_follow",
        {"clinic": ctx.slots["_clinic"], **ctx.refs},
        plan_id=ctx.plan_id,
    )
    return {"ref": message["id"]}


def _summarise_visit(slots: dict[str, Any], results: list[dict[str, Any]], status: str) -> str:
    by_step = {result["step"]: result for result in results}
    ticket = by_step.get("create_ticket", {}).get("ref")
    if status == "failed" or not ticket:
        return (
            "I could not complete this, and nothing was booked. "
            f"Please try again or call {SUPPORT_PHONE}."
        )
    said = [f"Ticket {ticket} is raised"]
    part = by_step.get("reserve_part")
    if part and part["status"] == "done":
        said.append(
            f"{slots['part']} is on backorder"
            if part.get("degraded")
            else f"{slots['part']} is reserved"
        )
    visit = by_step.get("book_visit", {})
    if visit.get("status") == "done":
        said.append(f"the engineer visit is booked for {visit['detail']}")
        return limit_words(", ".join(said) + ". The clinic has been messaged.", SAY_MAX_WORDS)
    said.append(f"but {visit.get('detail') or 'the visit could not be booked'}")
    return limit_words(
        ", ".join(said) + ". The dispatch desk will schedule the visit and call the clinic.",
        SAY_MAX_WORDS,
    )


FAULT_TO_VISIT = Workflow(
    name="fault_to_visit",
    prepare=_prepare_visit,
    steps={
        "log_fault": StepDef(_log_fault),  # no undo: a fault that happened is a fact
        "check_entitlement": StepDef(_check_entitlement),
        "create_ticket": StepDef(_create_visit_ticket, undo=cancel_ticket),
        "reserve_part": StepDef(
            _reserve_part,
            critical=False,
            undo=lambda ctx, ref: ctx.deps.ops.release_reservation(ref),
        ),
        "book_visit": StepDef(
            _book_visit, critical=False, undo=lambda ctx, ref: ctx.deps.ops.cancel_visit(ref)
        ),
        # The point of no return, so it runs last: the clinic is never told about
        # something that was then undone.
        "notify_clinic": StepDef(_notify_clinic),
    },
    summarise=_summarise_visit,
    slot_names=("serial", "fault_code", "symptom", "part", "preferred_window", "customer_consent"),
    consent_covers=("serial", "fault_code", "part"),
)


# --------------------------------------------------------------------------
# ticket and fault: one record each (the agent's original two actions)
# --------------------------------------------------------------------------


def _prepare_ticket(
    raw: dict[str, Any], deps: Deps, today: date, session_id: str | None
) -> Prepared:
    data = TicketCreate.model_validate({**raw, "session_id": session_id})
    step = PlannedStep(
        name="create_ticket", summary=f"raise a {data.priority.value} priority ticket"
    )
    return Prepared(slots=data.model_dump(mode="json", exclude_none=True), steps=[step])


def _create_plain_ticket(ctx: StepContext) -> StepResult:
    ticket = ctx.deps.tickets.create_ticket(
        TicketCreate.model_validate({**ctx.slots, "plan_id": ctx.plan_id})
    )
    return {"ref": ticket.id, "record": ticket.model_dump(mode="json")}


def _prepare_fault(
    raw: dict[str, Any], deps: Deps, today: date, session_id: str | None
) -> Prepared:
    """Check the device id and fault code of a plain fault log before it is proposed."""
    data = DeviceFaultCreate.model_validate({**raw, "session_id": session_id})
    out = Prepared(slots=data.model_dump(mode="json", exclude_none=True))
    serial = check_serial(data.device_id, deps.ops.serials(), must_be_registered=False)
    if serial.ok:
        out.slots["device_id"] = serial.value
        out.slots["_registered"] = serial.registered
    else:
        out.invalid.append(invalid("device_id", data.device_id, serial.candidates, SERIAL_HINT))
    if data.fault_code:
        code = check_fault_code(data.fault_code, list(deps.facts.fault_codes(today)))
        if code.ok:
            out.slots["fault_code"] = code.value
        else:
            out.invalid.append(invalid("fault_code", data.fault_code, code.candidates))
    out.steps = [PlannedStep(name="log_fault", summary="log the fault")]
    return out


def _summarise_single(slots: dict[str, Any], results: list[dict[str, Any]], status: str) -> str:
    ref = results[0].get("ref") if results else None
    return f"Saved as {ref}." if status == "done" and ref else "It could not be saved."


TICKET = Workflow(
    name="ticket",
    prepare=_prepare_ticket,
    steps={"create_ticket": StepDef(_create_plain_ticket, undo=cancel_ticket)},
    summarise=_summarise_single,
)
FAULT = Workflow(
    name="fault",
    prepare=_prepare_fault,
    steps={"log_fault": StepDef(_log_fault)},
    summarise=_summarise_single,
)
