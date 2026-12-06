"""What a customer is entitled to, worked out from facts and dates. No model is involved.

Every number here comes from a `FactRecord` (see facts.py), chosen by date:

- Warranty terms are the ones in force on the invoice date. A customer keeps the terms
  they bought under, even after a newer policy replaces them.
- Service plan terms are the ones in force on the day the plan started.
- Part prices and travel rules are today's.

The result lists short English reasons, used as they are in the read-back, and the entries
and versions the decision rests on, which go into the audit log.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from voice_agent.workflows.facts import FactBook, FactRecord, SourceRef

DEVICE = "device"
PLAN_NAMES = {"basic": "Suraksha Basic", "plus": "Suraksha Plus", "premium": "Suraksha Premium"}
# A plan is sold per device per year (service-plans entries: "Prices are per device per year").
PLAN_TERM_MONTHS = 12


class Asset(BaseModel):
    """One device in the field, as the (mock) asset register holds it."""

    serial: str
    model: str = Field(description="Product id used by the knowledge base, e.g. 'pulsekit-p12'")
    clinic_id: str
    invoice_date: date
    delivery_date: date
    plan: str | None = Field(default=None, description="basic, plus or premium")
    plan_start: date | None = None
    subsidy: bool = False
    distance_km: int = Field(default=0, description="From the nearest authorised service centre")
    metro: bool = False


class Charge(BaseModel):
    label: str
    inr: int


class Entitlement(BaseModel):
    serial: str
    component: str
    in_warranty: bool
    expires_on: date | None = Field(description="First day the component is out of warranty")
    plan: str | None = Field(description="The active plan's name, or None")
    part_covered: bool = Field(description="A replacement part would be free")
    labour_covered: bool
    response_hours: int | None = None
    response_working_days: int | None = None
    charges: list[Charge] = Field(default_factory=list)
    chargeable_inr: int = 0
    labour_quote_needed: bool = Field(
        default=False, description="Labour is chargeable but no rate is on record"
    )
    reasons: list[str] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)


def add_months(day: date, months: int) -> date:
    """The same day of the month `months` later, or that month's last day if it is shorter."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    for last in (day.day, 30, 29, 28):
        try:
            return date(year, month, last)
        except ValueError:
            continue
    raise ValueError(f"no such month: {year}-{month}")


def rupees(amount: int) -> str:
    return f"{amount:,} rupees"


def check_entitlement(
    asset: Asset,
    facts: FactBook,
    *,
    today: date,
    component: str = DEVICE,
    part: str | None = None,
) -> Entitlement:
    """Decide warranty, plan cover and charges for a service visit to this device.

    `component` is the part of the device at fault ("device", "battery", "patient_cable");
    `part` is the part number to be fitted, if the fault calls for one.
    """
    reasons: list[str] = []
    sources: list[SourceRef] = []

    warranty = facts.terms("warranty", asset.model, asset.invoice_date)
    in_warranty, expires_on = _warranty(asset, warranty, component, today, reasons)
    if warranty is not None:
        sources.append(warranty.source)

    plan = _active_plan(asset, facts, today)
    plan_name = PLAN_NAMES.get(asset.plan or "", asset.plan) if plan is not None else None
    part_by_plan = labour_by_plan = False
    response_hours = response_days = None
    if plan is not None:
        sources.append(plan.source)
        part_by_plan, labour_by_plan = _plan_cover(asset, plan, component, in_warranty, reasons)
        response_hours, response_days = _response(asset, plan)

    part_covered = in_warranty or part_by_plan
    labour_covered = in_warranty or labour_by_plan
    charges: list[Charge] = []
    if part and not part_covered:
        charges += _part_charge(part, facts, today, reasons, sources)
    charges += _travel_charge(asset, warranty, reasons)
    labour_quote_needed = not labour_covered
    if labour_quote_needed:
        # No labour rate is in the knowledge base, so none is invented here.
        reasons.append("labour is chargeable and will be quoted by the service desk")

    return Entitlement(
        serial=asset.serial,
        component=component,
        in_warranty=in_warranty,
        expires_on=expires_on,
        plan=plan_name,
        part_covered=part_covered,
        labour_covered=labour_covered,
        response_hours=response_hours,
        response_working_days=response_days,
        charges=charges,
        chargeable_inr=sum(charge.inr for charge in charges),
        labour_quote_needed=labour_quote_needed,
        reasons=reasons,
        sources=_unique(sources),
    )


def _warranty(
    asset: Asset, terms: FactRecord | None, component: str, today: date, reasons: list[str]
) -> tuple[bool, date | None]:
    name = component.replace("_", " ")
    if terms is None:
        reasons.append(f"no warranty terms are on record for a {asset.invoice_date} invoice")
        return False, None
    # A component with no period of its own (for example the battery in an older policy)
    # follows the main device warranty.
    months = terms.facts.get(f"{component}_warranty_months") if component != DEVICE else None
    if months is None:
        months = terms.facts.get("warranty_months")
    if months is None:
        reasons.append(f"{terms.title} gives no warranty period")
        return False, None
    expires_on = add_months(asset.invoice_date, int(months))
    if today < expires_on:
        reasons.append(f"the {name} is under warranty until {expires_on:%d %B %Y}")
        return True, expires_on
    reasons.append(f"the {int(months)}-month {name} warranty ended on {expires_on:%d %B %Y}")
    return False, expires_on


def _active_plan(asset: Asset, facts: FactBook, today: date) -> FactRecord | None:
    """The terms of the device's service plan if it has one that is running today."""
    if not asset.plan or asset.plan_start is None:
        return None
    if not asset.plan_start <= today < add_months(asset.plan_start, PLAN_TERM_MONTHS):
        return None
    return facts.terms("service_plan", asset.model, asset.plan_start)


def _plan_cover(
    asset: Asset, plan: FactRecord, component: str, in_warranty: bool, reasons: list[str]
) -> tuple[bool, bool]:
    """(parts free, labour free) under the plan. Unknown cover is never assumed free."""
    name = PLAN_NAMES.get(asset.plan or "", asset.plan or "")
    covers_parts = plan.facts.get(f"{asset.plan}_covers_parts")
    covers_labour = plan.facts.get(f"{asset.plan}_covers_labour")
    if covers_parts is None and covers_labour is None:
        if not in_warranty:
            reasons.append(f"what {name} covers under {plan.title} is not on record")
        return False, False
    excluded = {
        item.strip()
        for item in str(plan.facts.get(f"{asset.plan}_parts_excluded", "")).split(",")
        if item.strip()
    }
    part_free = bool(covers_parts) and component not in excluded
    if not in_warranty:
        if part_free:
            reasons.append(f"{name} covers the part")
        elif component in excluded:
            reasons.append(f"{name} does not cover the {component.replace('_', ' ')}")
        else:
            reasons.append(f"{name} does not cover parts")
    return part_free, bool(covers_labour)


def _response(asset: Asset, plan: FactRecord) -> tuple[int | None, int | None]:
    hours = plan.facts.get(f"{asset.plan}_response_hours")
    if asset.metro and plan.facts.get(f"{asset.plan}_response_hours_metro") is not None:
        hours = plan.facts[f"{asset.plan}_response_hours_metro"]
    days = plan.facts.get(f"{asset.plan}_response_working_days")
    return (int(hours) if hours is not None else None, int(days) if days is not None else None)


def _part_charge(
    part: str, facts: FactBook, today: date, reasons: list[str], sources: list[SourceRef]
) -> list[Charge]:
    priced = facts.parts(today).get(part)
    if priced is None:
        reasons.append(f"part {part} is chargeable; its price is not on record")
        return []
    record, price = priced
    sources.append(record.source)
    reasons.append(f"part {part} is chargeable at {rupees(price)}")
    return [Charge(label=f"part {part}", inr=price)]


def _travel_charge(asset: Asset, warranty: FactRecord | None, reasons: list[str]) -> list[Charge]:
    """Travel beyond the free radius is charged per kilometre, in or out of warranty."""
    if warranty is None:
        return []
    radius = warranty.facts.get("onsite_free_radius_km")
    rate = warranty.facts.get("travel_charge_inr_per_km")
    if radius is None or rate is None or asset.distance_km <= int(radius):
        return []
    extra = asset.distance_km - int(radius)
    amount = extra * int(rate)
    reasons.append(f"travel beyond {radius} km is charged: {rupees(amount)} for {extra} km")
    return [Charge(label=f"travel, {extra} km beyond {radius} km", inr=amount)]


def _unique(sources: list[SourceRef]) -> list[SourceRef]:
    seen: dict[str, SourceRef] = {}
    for source in sources:
        seen.setdefault(source.cite, source)
    return list(seen.values())


RETURN_REASONS = ("doa", "faulty", "unwanted")


class ReturnDecision(BaseModel):
    """What may be done with a device the customer wants to send back."""

    replace_allowed: bool
    refund_allowed: bool
    decision: str | None = Field(
        default=None, description="'replace' or 'refund' once everything needed is known"
    )
    needs: str | None = Field(
        default=None, description="The one answer still needed before it can be decided"
    )
    restocking_fee_percent: int = 0
    dispatch_working_days: int | None = Field(
        default=None, description="Replacement leaves this many working days after pickup"
    )
    refund_working_days: int | None = None
    reasons: list[str] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)

    @property
    def refused(self) -> bool:
        return not (self.replace_allowed or self.refund_allowed)


def check_return(
    asset: Asset,
    facts: FactBook,
    *,
    reason: str,
    today: date,
    box_kept: bool | None = None,
    sealed: bool | None = None,
) -> ReturnDecision:
    """Dead-on-arrival and return rules, counted in days from delivery.

    `reason` is "doa" (does not work on delivery), "faulty" (stopped working) or
    "unwanted". The policy has one rule for a device that does not work, the
    dead-on-arrival window, so "faulty" is judged by it too: past that window a fault is a
    warranty repair, not a replacement. `box_kept` (for a replacement) and `sealed` (for a
    refund) are what the customer says about the box; while one that matters is unknown,
    `needs` names it and `decision` stays None.
    """
    terms = facts.terms("returns", asset.model, asset.delivery_date)
    if terms is None:
        return ReturnDecision(
            replace_allowed=False,
            refund_allowed=False,
            reasons=["no return terms are on record for this product"],
        )
    out = ReturnDecision(replace_allowed=False, refund_allowed=False, sources=[terms.source])
    days = (today - asset.delivery_date).days
    if days < 0:
        out.reasons.append("the register shows this device as not delivered yet")
        return out
    ago = f"delivered {days} days ago"
    if reason in ("doa", "faulty"):
        limit = int(terms.facts["doa_days"])
        if days > limit:
            out.reasons.append(f"{ago}, past the {limit}-day dead-on-arrival window")
            if reason == "faulty":
                out.reasons.append("a later fault is repaired under warranty, not replaced")
            return out
        out.reasons.append(f"{ago}, within the {limit}-day dead-on-arrival window")
        if box_kept is False:
            out.reasons.append(
                "the original box and all accessories must be kept for a replacement"
            )
            return out
        out.replace_allowed = True
        if box_kept is None:
            out.needs = "box_and_accessories_kept"
        else:
            out.decision = "replace"
        if terms.facts.get("replacement_dispatch_working_days") is not None:
            out.dispatch_working_days = int(terms.facts["replacement_dispatch_working_days"])
        return out

    limit = int(terms.facts["return_days"])
    within = days <= limit
    out.reasons.append(
        f"{ago}, within the {limit}-day return window"
        if within
        else f"{ago}, past the {limit}-day return window"
    )
    if asset.subsidy and not terms.facts.get("subsidy_refund_allowed", True):
        out.reasons.append("subsidy devices can be replaced if faulty, not refunded")
        return out
    if not within:
        return out
    out.refund_allowed = True
    if sealed is None:
        out.needs = "sealed_box"
        return out
    out.decision = "refund"
    if not sealed:
        # An opened device comes back with the fee the policy states; no fee is assumed
        # if the policy does not give one.
        out.restocking_fee_percent = int(terms.facts.get("restocking_fee_percent", 0))
        out.reasons.append(
            f"an opened device is refunded less a {out.restocking_fee_percent} percent "
            "restocking fee"
            if out.restocking_fee_percent
            else "the restocking fee for an opened device is not on record"
        )
    else:
        out.reasons.append("an unused device in its sealed box is refunded in full")
    if terms.facts.get("refund_working_days") is not None:
        out.refund_working_days = int(terms.facts["refund_working_days"])
    return out
