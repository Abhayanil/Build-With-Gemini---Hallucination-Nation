"""Who is asking, and which plans need a second person to sign them off.

READ THIS BEFORE RELYING ON IT. The app has no sign-in yet, so nobody's identity is
checked. Every voice session acts as one demo requester and every approval is recorded
under one demo approver; both carry `verified: False`, and that flag is written into the
plan and the audit log so nobody mistakes these names for people.

What the code does enforce, whoever is asking:

- a plan that needs sign-off cannot run until an approval has been recorded for it;
- the approval must come from an actor whose role may approve, and whose id differs from
  the requester's;
- each plan gets one decision (approve or decline), and it cannot be changed afterwards.

What it does not enforce: that the requester or the approver is who the record says. The
only thing that stops someone approving is that approvals are not reachable from the web:
there is no HTTP route for them, so approving takes access to the server (see
approvals.py). That is an operational barrier, not access control. When sign-in arrives,
build the `Actor` from the verified identity and set `verified=True`; the rules below do
not change.

The limits in rupees and the role table come from the workflow design (issue #9), not
from the knowledge base. They are company policy for the engine, held here as settings.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

FIELD_ENGINEER, SUPPORT_AGENT = "field_engineer", "support_agent"
DISPATCHER, SUPERVISOR = "dispatcher", "supervisor"
ROLES = (FIELD_ENGINEER, SUPPORT_AGENT, DISPATCHER, SUPERVISOR)

# Above this order total a field engineer's order needs sign-off.
FIELD_ENGINEER_ORDER_LIMIT_INR = 20_000
APPROVER_ROLE = SUPERVISOR


@dataclass(frozen=True)
class Actor:
    id: str
    role: str
    # True only when the id came from a sign-in the server checked. Never true today.
    verified: bool = False

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"unknown role {self.role!r}; expected one of {', '.join(ROLES)}")

    def as_record(self) -> dict[str, Any]:
        return asdict(self)


def demo_requester(role: str = FIELD_ENGINEER) -> Actor:
    """The stand-in for whoever is speaking. Not a signed-in user."""
    return Actor(id="demo-user", role=role)


# The stand-in for a supervisor. Not a signed-in user.
DEMO_APPROVER = Actor(id="demo-supervisor", role=SUPERVISOR)


def approval_reason(workflow: str, slots: dict[str, Any], actor: Actor) -> str | None:
    """Why this plan needs sign-off before it runs, or None if the actor may run it.

    `slots` are the checked slots of a plan that is ready, including the values the
    workflow derived (leading underscore), so the amounts here never come from the model.
    """
    if actor.role == SUPERVISOR:
        return None
    if workflow == "rma" and slots.get("_decision") == "refund":
        return "a refund needs supervisor approval"
    total = int(slots.get("_total_inr") or 0)
    if (
        workflow == "consumables_reorder"
        and actor.role == FIELD_ENGINEER
        and total > FIELD_ENGINEER_ORDER_LIMIT_INR
    ):
        return (
            f"an order above {FIELD_ENGINEER_ORDER_LIMIT_INR:,} rupees placed by a field "
            "engineer needs supervisor approval"
        )
    return None


def may_approve(approver: Actor, requester_id: str | None) -> str | None:
    """None if this actor may decide the plan, else why not."""
    if approver.role != APPROVER_ROLE:
        return f"only a {APPROVER_ROLE} may approve or decline a plan"
    if approver.id == requester_id:
        return "a plan cannot be approved by the person who asked for it"
    return None


def may_cancel_for_others(actor: Actor) -> bool:
    """Cancelling a plan from someone else's session is for dispatchers and supervisors."""
    return actor.role in (DISPATCHER, SUPERVISOR)
