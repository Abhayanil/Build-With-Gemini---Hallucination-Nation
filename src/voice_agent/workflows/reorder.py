"""The `consumables_reorder` workflow: order electrodes, paper and other parts for a clinic.

The model supplies which clinic, which part numbers and how many. Every price is looked up
here from the consumables facts of the knowledge base; the model cannot supply a price or
a total, and a part number with no price on record is refused, not guessed.

Steps: price the items, check stock, place the order (allocating stock), message the
clinic.

The knowledge base gives item prices only. It says nothing about delivery charges or tax
on consumables, so the read-back gives the total "before delivery and taxes" and says
those are to be quoted.
"""

from __future__ import annotations

import difflib
from datetime import date
from typing import Any

from voice_agent.workflows.backends import Clinic
from voice_agent.workflows.entitlement import rupees
from voice_agent.workflows.facts import SourceRef, compact
from voice_agent.workflows.registry import (
    READBACK_MAX_WORDS,
    READBACK_ROOM_FOR_APPROVAL,
    SAY_MAX_WORDS,
    SUPPORT_PHONE,
    Deps,
    PlannedStep,
    Prepared,
    StepContext,
    StepDef,
    StepFailed,
    StepResult,
    Workflow,
    first_that_fits,
    invalid,
    limit_words,
    missing,
    registered_asset,
)
from voice_agent.workflows.slots import say_grouped

# The most of one part in one order. An engine setting that keeps a misheard "fifty" from
# becoming "five hundred"; larger orders go through the sales desk.
MAX_QTY_PER_LINE = 50
QTY_HINT = f"A quantity is a whole number from 1 to {MAX_QTY_PER_LINE}."
NOT_QUOTED = "delivery and taxes are to be quoted"


def _find_clinic(heard: str, clinics: list[Clinic]) -> tuple[Clinic | None, list[str]]:
    """A clinic by its id or its name. (None, closest names) if neither matches."""
    wanted = compact(heard)
    for clinic in clinics:
        if wanted in (compact(clinic.id), compact(clinic.name)):
            return clinic, []
    names = {compact(clinic.name): clinic.name for clinic in clinics}
    close = difflib.get_close_matches(wanted, list(names), n=3, cutoff=0.5)
    return None, [names[name] for name in close]


def _read_items(raw: Any, known: dict[str, str], out: Prepared) -> list[dict[str, Any]]:
    """Check the requested lines. Lines for the same part are added together."""
    if not isinstance(raw, list):
        out.invalid.append(invalid("items", raw, sorted(known.values()), QTY_HINT))
        return []
    wanted: dict[str, int] = {}
    for item in raw:
        fields = item if isinstance(item, dict) else {}
        heard = str(fields.get("part_number") or fields.get("part") or "")
        part = known.get(compact(heard))
        if part is None:
            close = difflib.get_close_matches(compact(heard), list(known), n=3, cutoff=0.5)
            candidates = [known[name] for name in close] or sorted(known.values())
            out.invalid.append(invalid("items", heard or item, candidates))
            continue
        qty = fields.get("qty", fields.get("quantity"))
        if isinstance(qty, str) and qty.strip().isdigit():
            qty = int(qty)
        if isinstance(qty, float) and qty.is_integer():
            qty = int(qty)
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
            out.invalid.append(invalid("items", f"{qty} of {part}", [], QTY_HINT))
            continue
        wanted[part] = wanted.get(part, 0) + qty
    for part, qty in wanted.items():
        if qty > MAX_QTY_PER_LINE:
            out.invalid.append(invalid("items", f"{qty} of {part}", [], QTY_HINT))
    return [{"part_number": part, "qty": wanted[part]} for part in sorted(wanted)]


def _price(
    items: list[dict[str, Any]], deps: Deps, today: date
) -> tuple[list[dict[str, Any]], list[SourceRef]]:
    """The order lines with today's prices, and the entries the prices come from."""
    priced = deps.facts.parts(today)
    lines: list[dict[str, Any]] = []
    sources: dict[str, SourceRef] = {}
    for item in items:
        part = item["part_number"]
        if part not in priced:
            raise StepFailed(f"{part} is no longer on the price list")
        record, unit = priced[part]
        sources.setdefault(record.source.cite, record.source)
        lines.append(
            {
                "part": part,
                "name": str(record.facts.get(f"name_{part}", "part")),
                "qty": item["qty"],
                "unit_inr": unit,
                "line_inr": unit * item["qty"],
            }
        )
    return lines, list(sources.values())


def _short(lines: list[dict[str, Any]], deps: Deps) -> list[str]:
    """The parts no single depot can supply in full right now."""
    return [
        line["part"]
        for line in lines
        if max(deps.ops.free_units(line["part"]).values(), default=0) < line["qty"]
    ]


def _prepare_reorder(
    raw: dict[str, Any], deps: Deps, today: date, session_id: str | None
) -> Prepared:
    out = Prepared(slots={})
    slots = out.slots
    clinic: Clinic | None = None
    if raw.get("clinic_id"):
        clinic, close = _find_clinic(str(raw["clinic_id"]), deps.ops.clinics())
        if clinic is None:
            out.invalid.append(invalid("clinic_id", raw["clinic_id"], close, codes=False))
        else:
            slots["clinic_id"] = clinic.id
    elif raw.get("serial"):
        asset = registered_asset(raw, deps, out, "")
        clinic = deps.ops.clinic(asset.clinic_id) if asset else None
    else:
        ask = "Which clinic is the order for? Give the clinic's name or a device serial number."
        out.missing.append(missing("clinic_id", ask))

    priced = deps.facts.parts(today)
    items: list[dict[str, Any]] = []
    if raw.get("items"):
        items = _read_items(raw["items"], {compact(part): part for part in priced}, out)
        if not out.invalid or all(bad["name"] != "items" for bad in out.invalid):
            slots["items"] = items
    else:
        out.missing.append(missing("items", "Which items, and how many of each?"))

    given_address = str(raw.get("delivery_address") or "").strip()
    if given_address:
        slots["delivery_address"] = given_address
    if clinic is not None and not (given_address or clinic.address):
        ask = "No address is on record for this clinic. Where should the order be delivered?"
        out.missing.append(missing("delivery_address", ask))
    if clinic is None or not out.ready:
        return out

    lines, out.sources = _price(items, deps, today)
    total = sum(line["line_inr"] for line in lines)
    slots.update(
        _clinic_id=clinic.id,
        _clinic=clinic.name,
        _phone=clinic.phone,
        _region=clinic.region,
        _address=given_address or clinic.address,
        _lines=lines,
        _total_inr=total,
    )
    short = _short(lines, deps)
    out.steps = [
        PlannedStep(name="price_lookup", summary="price the items from the price list"),
        PlannedStep(name="check_stock", summary="check stock"),
        PlannedStep(
            name="create_order",
            summary="order " + _items_spoken(lines, names=False),
            chargeable=True,
        ),
        PlannedStep(name="notify_clinic", summary="message the clinic"),
    ]
    out.readback = _readback(slots, short, bool(given_address))
    out.card = _card(slots, out, short)
    return out


def _items_spoken(lines: list[dict[str, Any]], *, names: bool) -> str:
    said = [
        f"{line['qty']} {line['part']}" + (f" {line['name']}" if names else "") for line in lines
    ]
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]


def _readback(slots: dict[str, Any], short: list[str], own_address: bool) -> str:
    lines = slots["_lines"]
    total = f"total {rupees(slots['_total_inr'])}; {NOT_QUOTED}"
    where = f", delivered to {slots['_address']}" if own_address else ""
    stock = (
        f" {' and '.join(short)} {'is' if len(short) == 1 else 'are'} short and will be "
        "backordered."
        if short
        else ""
    )
    opening = f"For {slots['_clinic']}: I will order"
    return first_that_fits(
        [
            f"{opening} {_items_spoken(lines, names=named)}{where}, {total}, and message "
            f"the clinic.{stock}"
            for named in (True, False)
        ],
        READBACK_MAX_WORDS - READBACK_ROOM_FOR_APPROVAL,
    )


def _card(slots: dict[str, Any], out: Prepared, short: list[str]) -> dict[str, Any]:
    lines = [
        {
            **line,
            "say_as": say_grouped(line["part"]),
            "stock": "backorder likely" if line["part"] in short else "in stock",
        }
        for line in slots["_lines"]
    ]
    return {
        "title": f"Order for {slots['_clinic']}",
        "fields": [
            {"label": "Clinic", "value": slots["_clinic"]},
            {"label": "Deliver to", "value": slots["_address"]},
            {"label": "Delivery and taxes", "value": "To be quoted"},
        ],
        "lines": lines,
        "steps": [step.model_dump() for step in out.steps],
        "charges": [
            {"label": f"{line['qty']} x {line['part']} {line['name']}", "inr": line["line_inr"]}
            for line in lines
        ],
        "chargeable_inr": slots["_total_inr"],
        "total_excludes": ["delivery", "taxes"],
        "reasons": [NOT_QUOTED],
        "sources": [source.model_dump() for source in out.sources],
        "readback": out.readback,
    }


def _price_lookup(ctx: StepContext) -> StepResult:
    """Read-only. Prices are looked up again, so nothing is ordered at a price other than
    the one the user heard."""
    lines, sources = _price(ctx.slots["items"], ctx.deps, ctx.today)
    total = sum(line["line_inr"] for line in lines)
    if total != ctx.slots["_total_inr"]:
        raise StepFailed("a price has changed since the read-back, so nothing was ordered")
    return {
        "detail": f"total {rupees(total)} before delivery and taxes",
        "kb_sources": [source.cite for source in sources],
    }


def _check_stock(ctx: StepContext) -> StepResult:
    """Read-only. The order step does the allocating; this records what was free."""
    short = _short(ctx.slots["_lines"], ctx.deps)
    if short:
        return {"detail": f"short of {', '.join(short)}: backorder"}
    return {"detail": "every item is in stock"}


def _create_order(ctx: StepContext) -> StepResult:
    slots = ctx.slots
    clinic = ctx.deps.ops.clinic(slots["_clinic_id"])
    if clinic is None:
        raise StepFailed(f"{slots['_clinic']} is no longer on record")
    order = ctx.deps.ops.create_order(
        clinic, slots["_lines"], address=slots["_address"], plan_id=ctx.plan_id
    )
    waiting = [line["part"] for line in order["lines"] if line["status"] == "backorder"]
    if waiting:
        detail = f"{' and '.join(waiting)} {'is' if len(waiting) == 1 else 'are'} on backorder"
        return {"ref": order["id"], "detail": detail, "degraded": True}
    return {"ref": order["id"], "detail": f"total {rupees(order['total_inr'])}"}


def _notify_clinic(ctx: StepContext) -> StepResult:
    message = ctx.deps.ops.queue_message(
        ctx.slots["_phone"],
        "order_placed",
        {"clinic": ctx.slots["_clinic"], "total_inr": ctx.slots["_total_inr"], **ctx.refs},
        plan_id=ctx.plan_id,
    )
    return {"ref": message["id"]}


def _summarise(slots: dict[str, Any], results: list[dict[str, Any]], status: str) -> str:
    by_step = {result["step"]: result for result in results}
    order = by_step.get("create_order", {})
    if status == "failed" or not order.get("ref"):
        why = next((r["detail"] for r in results if r["status"] == "failed"), "")
        return limit_words(
            f"I could not place the order{': ' + why if why else ''}. Nothing was ordered. "
            f"Please try again or call {SUPPORT_PHONE}.",
            SAY_MAX_WORDS,
        )
    text = (
        f"Order {order['ref']} is placed for {slots['_clinic']}, total "
        f"{rupees(slots['_total_inr'])} before delivery and taxes."
    )
    if order.get("degraded"):
        text += f" {order['detail']}."
    return limit_words(text + " The clinic has been messaged.", SAY_MAX_WORDS)


CONSUMABLES_REORDER = Workflow(
    name="consumables_reorder",
    prepare=_prepare_reorder,
    steps={
        "price_lookup": StepDef(_price_lookup),
        "check_stock": StepDef(_check_stock, critical=False),
        "create_order": StepDef(
            _create_order, undo=lambda ctx, ref: ctx.deps.ops.cancel_order(ref)
        ),
        # The point of no return, so it runs last.
        "notify_clinic": StepDef(_notify_clinic),
    },
    summarise=_summarise,
    slot_names=("clinic_id", "serial", "items", "delivery_address"),
)
