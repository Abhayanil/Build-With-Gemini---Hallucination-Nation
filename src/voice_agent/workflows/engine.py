"""The plan engine: propose, execute, cancel and look up multi-step operational writes.

The Live model fills slots and speaks. Everything else is decided here, in code: what is
missing, what the customer is entitled to, the order of the steps, retries, and undoing
completed steps when a critical one fails (a saga). Nothing in this module calls a model.

Guarantees:

- Each step runs under an idempotency key, sha256("<plan id>:<step>"). The result is
  stored under that key, and a repeat returns the stored result instead of writing again.
- A plan's outcome is stored on the plan, so executing it again, or after a restart,
  returns the same answer.
- Every event goes to the audit log (see audit.py) with the knowledge entries and versions
  the decision used.

What it does not do: decide whether the user said yes. `execute` must only be called by
code that has checked that (the confirmation gate in live/tools.py does).

Sign-off. Some plans need a second person (see roles.py for which, and for what is and is
not enforced while the app has no sign-in). For those, `execute` does not run the steps:
after the user's yes it parks the plan as "pending_approval". Only `approve` runs it, and
`approve` accepts nothing but a plan in that state, so a plan that needs sign-off always
has both the user's confirmed yes and an approver's decision behind it, in that order.

Later work. `sweep` releases part holds that have run out and sends queued messages. It
is called by the worker (worker.py); both halves take the time from the engine's clock.

Limits of the mock: a step's record and its idempotency entry are two writes, not one
transaction, so a crash between them could repeat that one step on the next attempt. A
real backend closes that gap by taking the idempotency key itself.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from voice_agent.contracts import TicketStore
from voice_agent.workflows.audit import AuditLog, digest
from voice_agent.workflows.backends import HOLD_HOURS, OpsBackends, Sender, demo_sender
from voice_agent.workflows.catalog import WORKFLOWS
from voice_agent.workflows.docstore import DocStore, SqliteDocStore, create_numbered
from voice_agent.workflows.facts import FactBook, compact, load_facts
from voice_agent.workflows.registry import (
    Deps,
    Prepared,
    StepContext,
    StepFailed,
    Workflow,
)
from voice_agent.workflows.roles import (
    APPROVER_ROLE,
    Actor,
    approval_reason,
    demo_requester,
    may_approve,
    may_cancel_for_others,
)

logger = logging.getLogger(__name__)

PLANS, OPERATIONS, DECISIONS = "plans", "operations", "approval_decisions"

COLLECTING = "collecting"
REFUSED = "rejected"  # the request cannot be done as asked; the slots can still change
AWAITING = "awaiting_confirmation"
PENDING = "pending_approval"  # the user said yes; waiting for an approver
EXECUTING = "executing"
DONE, PARTIAL, FAILED, CANCELLED = "done", "partial", "failed", "cancelled"
DECLINED = "declined"  # an approver said no
FINISHED = (DONE, PARTIAL, FAILED, CANCELLED, DECLINED)
# From these on, the plan is what the user agreed to: `propose` no longer changes it.
FROZEN = (*FINISHED, EXECUTING, PENDING)

# Added to the read-back of a plan that needs sign-off, so the user agrees knowing it.
APPROVAL_NOTE = "This needs supervisor approval first."


class ApprovalError(Exception):
    """An approve or decline that cannot be applied. The message is safe to show."""


# Waits before the second and third attempt of a step that failed in a way worth retrying.
RETRY_DELAYS = (0.15, 0.6)
_RETRYABLE_NAMES = {"Aborted", "ServiceUnavailable", "DeadlineExceeded", "OperationalError"}

# The customers are in India, so "today" for warranty and visit dates is the Indian date.
_INDIA = ZoneInfo("Asia/Kolkata")

StepListener = Callable[[dict[str, Any]], None]


def step_key(plan_id: str, step: str) -> str:
    return hashlib.sha256(f"{plan_id}:{step}".encode()).hexdigest()


def _retryable(exc: Exception) -> bool:
    """Timeouts and "try again" errors from the database. Matched by name so the Firestore
    library is not imported in local development."""
    return isinstance(exc, TimeoutError | ConnectionError) or (
        type(exc).__name__ in _RETRYABLE_NAMES
    )


class PlanEngine:
    def __init__(
        self,
        tickets: TicketStore,
        store: DocStore,
        facts: FactBook,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] = time.sleep,
        actor: Actor | None = None,
        sender: Sender = demo_sender,
    ) -> None:
        self._store = store
        self._clock = clock
        self._sleep = sleep
        # Who a session acts as when it does not say. With no sign-in this is always the
        # demo requester; see roles.py.
        self.actor = actor or demo_requester()
        self._sender = sender
        self.ops = OpsBackends(store, clock, on_hold_expired=self._hold_expired)
        self.audit = AuditLog(store, clock)
        self._deps = Deps(tickets=tickets, ops=self.ops, facts=facts)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    @classmethod
    def in_memory(cls, tickets: TicketStore, knowledge_dir: Path | None = None) -> PlanEngine:
        """An engine whose workflow records live in memory. For tests and as a fallback."""
        return cls(tickets, SqliteDocStore(), load_facts(knowledge_dir))

    def today(self) -> date:
        return self._clock().astimezone(_INDIA).date()

    # -- propose -----------------------------------------------------------

    def propose(
        self,
        workflow: str,
        slots: dict[str, Any],
        *,
        session_id: str | None,
        plan_id: str | None = None,
        actor: Actor | None = None,
    ) -> dict[str, Any]:
        """Start a plan, or add what was learned to one. Writes no operational record.

        Returns the plan as the model should see it, plus a "card" for the browser when
        the plan is ready to confirm. An unknown plan id, or one from another session,
        starts a new plan rather than touching someone else's. `actor` is who is asking;
        it is fixed when the plan starts.
        """
        flow = WORKFLOWS[workflow]
        plan = self._own_plan(plan_id, session_id, workflow) or self._new_plan(
            workflow, session_id, actor
        )
        with self._lock(plan["id"]):
            plan = self._store.get(PLANS, plan["id"]) or plan
            if plan["status"] in FROZEN:
                return self.outcome(plan)  # the user agreed to it; it cannot be changed now
            given = {k: v for k, v in slots.items() if k in flow.slot_names and v not in (None, "")}
            raw = {**_user_slots(plan["slots"]), **given}
            if (
                _changed(plan["slots"], given, flow.consent_covers)
                and "customer_consent" not in given
            ):
                # The customer agreed to pay for something else (another device or part),
                # so that yes does not carry over: it is asked again with the new charges.
                raw.pop("customer_consent", None)
            prepared = self._prepare(flow, raw, plan)
            return self._store_proposal(plan, prepared)

    def _prepare(self, flow: Workflow, raw: dict[str, Any], plan: dict[str, Any]) -> Prepared:
        return flow.prepare(raw, self._deps, self.today(), plan.get("session_id"))

    def _store_proposal(self, plan: dict[str, Any], prepared: Prepared) -> dict[str, Any]:
        steps = [step.model_dump() for step in prepared.steps]
        who = _actor_of(plan)
        cites = [source.cite for source in prepared.sources]
        readback, approval = prepared.readback, None
        if prepared.ready and (why := approval_reason(plan["workflow"], prepared.slots, who)):
            readback = f"{readback} {APPROVAL_NOTE}"
            approval = {
                "required": True,
                "reason": why,
                "approver_role": APPROVER_ROLE,
                "state": "not_requested",
            }
        new_hash = (
            digest({"workflow": plan["workflow"], "slots": prepared.slots, "steps": steps})
            if prepared.ready
            else ""
        )
        changed = new_hash != plan.get("hash")
        refusal = digest(prepared.refused) if prepared.refused else ""
        newly_refused = refusal != plan.get("refusal", "")
        plan.update(
            slots=prepared.slots,
            steps=steps,
            status=AWAITING if prepared.ready else REFUSED if prepared.refused else COLLECTING,
            hash=new_hash,
            readback=readback,
            sources=[source.model_dump() for source in prepared.sources],
            approval=approval,
            refused=prepared.refused,
            refusal=refusal,
        )
        self._store.put(PLANS, plan["id"], plan)
        if prepared.ready and changed:
            self.audit.record(
                plan["id"],
                "proposed",
                session_id=plan.get("session_id"),
                actor=who.id,
                role=who.role,
                request_hash=new_hash,
                kb_sources=cites,
                approval_needed=approval["reason"] if approval else None,
            )
        elif prepared.refused and newly_refused:
            # A refusal rests on the knowledge base too, so it is on record with its sources.
            self.audit.record(
                plan["id"],
                "refused",
                session_id=plan.get("session_id"),
                actor=who.id,
                role=who.role,
                detail="; ".join(prepared.refused),
                kb_sources=cites,
            )
        view: dict[str, Any] = {
            "plan_id": plan["id"],
            "status": plan["status"],
            "missing_slots": prepared.missing,
            "invalid_slots": prepared.invalid,
            "steps": steps,
            "sources": plan["sources"],
        }
        if prepared.entitlement is not None:
            view["entitlement"] = prepared.entitlement.model_dump(mode="json", exclude={"sources"})
        if prepared.eligibility is not None:
            view["eligibility"] = prepared.eligibility
        if prepared.refused:
            view["refused_reasons"] = prepared.refused
        if prepared.ready:
            card = {**prepared.card, "readback": readback}
            if approval:
                view["approval"] = card["approval"] = {
                    key: approval[key] for key in ("required", "reason", "approver_role")
                }
            view.update(readback=readback, hash=new_hash, card=card)
        return view

    # -- execute -----------------------------------------------------------

    def execute(
        self, plan_id: str, *, confirmation: str, on_step: StepListener | None = None
    ) -> dict[str, Any]:
        """Run a confirmed plan's steps in order and return the outcome.

        `confirmation` is what the user said, or "button": the caller has already checked
        it is a yes, and it is kept in the audit log. Calling this again for a plan that
        has run returns the stored outcome and writes nothing.

        A plan that needs sign-off is not run here. The yes is recorded, the plan becomes
        "pending_approval" and nothing is written until `approve`.
        """
        with self._lock(plan_id):
            plan = self._store.get(PLANS, plan_id)
            if plan is None:
                raise LookupError(f"no plan {plan_id}")
            if plan["status"] in FINISHED or plan["status"] == PENDING:
                return self.outcome(plan)
            if plan["status"] not in (AWAITING, EXECUTING):
                return {"plan_id": plan_id, "status": "not_confirmed", "results": [], "say": ""}
            if plan["status"] == AWAITING:
                who = _actor_of(plan)
                now = self._clock().isoformat()
                approval = plan.get("approval")
                if approval:
                    plan.update(
                        status=PENDING,
                        confirmed_at=now,
                        approval={**approval, "state": "pending", "requested_at": now},
                        say=(
                            "This needs supervisor approval, so nothing has been done yet. "
                            f"I have sent it for approval; the reference is {plan_id}."
                        ),
                    )
                else:
                    plan.update(status=EXECUTING, confirmed_at=now)
                self._store.put(PLANS, plan_id, plan)
                self.audit.record(
                    plan_id,
                    "confirmed",
                    actor=who.id,
                    role=who.role,
                    confirm_utterance=confirmation,
                    request_hash=plan["hash"],
                )
                if approval:
                    self.audit.record(
                        plan_id,
                        "approval_requested",
                        actor=who.id,
                        role=who.role,
                        detail=approval["reason"],
                        request_hash=plan["hash"],
                    )
                    return self.outcome(plan)
            # A plan found already "executing" was cut short (a restart, say). Running it
            # again is safe: finished steps return their stored results.
            return self._run(plan, on_step or (lambda _event: None))

    # -- sign-off ----------------------------------------------------------

    def approve(
        self,
        plan_id: str,
        *,
        approver: Actor,
        note: str = "",
        on_step: StepListener | None = None,
    ) -> dict[str, Any]:
        """Record an approver's yes for a plan that is waiting for it, then run the plan.

        Raises LookupError for an unknown plan, PermissionError if this actor may not
        approve it, and ApprovalError if the plan is not waiting for approval or already
        has a decision. See roles.py for what "may approve" does and does not check.
        """
        with self._lock(plan_id):
            plan = self._decide(plan_id, approver, "approved", note)
            plan["status"] = EXECUTING
            self._store.put(PLANS, plan_id, plan)
            self._audit_decision(plan, approver, "approved", note)
            return self._run(plan, on_step or (lambda _event: None))

    def decline(self, plan_id: str, *, approver: Actor, reason: str = "") -> dict[str, Any]:
        """Record an approver's no. The plan ends as "declined"; nothing was ever written."""
        with self._lock(plan_id):
            plan = self._decide(plan_id, approver, "declined", reason)
            why = f" Reason: {reason.strip()}." if reason.strip() else ""
            plan.update(
                status=DECLINED,
                say=f"The supervisor did not approve this, so nothing was done.{why}",
                finished_at=self._clock().isoformat(),
            )
            self._store.put(PLANS, plan_id, plan)
            self._audit_decision(plan, approver, "declined", reason)
            return self.outcome(plan)

    def _decide(self, plan_id: str, approver: Actor, decision: str, note: str) -> dict[str, Any]:
        """Check and record the one decision a plan gets. Returns the plan, updated in memory."""
        plan = self._store.get(PLANS, plan_id)
        if plan is None:
            raise LookupError(f"no plan {plan_id}")
        if plan["status"] != PENDING:
            raise ApprovalError(f"{plan_id} is not waiting for approval (it is {plan['status']})")
        if why := may_approve(approver, (plan.get("actor") or {}).get("id")):
            raise PermissionError(why)
        now = self._clock().isoformat()
        record = {
            "decision": decision,
            "by": approver.as_record(),
            "at": now,
            "note": note,
            "request_hash": plan["hash"],
        }
        # `create` lets exactly one decision through, even from two processes at once.
        if not self._store.create(DECISIONS, plan_id, record):
            earlier = self._store.get(DECISIONS, plan_id) or {}
            same = earlier.get("decision") == decision and earlier.get("by") == record["by"]
            if not same:
                raise ApprovalError(f"{plan_id} already has a decision: {earlier.get('decision')}")
            # The same decision again: the first try stopped before the plan was updated.
        plan["approval"] = {
            **(plan.get("approval") or {}),
            "state": decision,
            "decided_by": approver.as_record(),
            "decided_at": now,
            "note": note,
        }
        return plan

    def _audit_decision(
        self, plan: dict[str, Any], approver: Actor, decision: str, note: str
    ) -> None:
        self.audit.record(
            plan["id"],
            decision,
            actor=approver.id,
            role=approver.role,
            identity_verified=approver.verified,
            detail=note or None,
            request_hash=plan["hash"],
        )

    def pending_approvals(self) -> list[dict[str, Any]]:
        """The plans waiting for an approver, oldest first. Read-only."""
        return [
            {
                "plan_id": plan_id,
                "workflow": plan["workflow"],
                "readback": plan.get("readback", ""),
                "reason": (plan.get("approval") or {}).get("reason", ""),
                "requested_by": plan.get("actor"),
                "requested_at": (plan.get("approval") or {}).get("requested_at"),
                "steps": plan.get("steps", []),
                "sources": plan.get("sources", []),
            }
            for plan_id, plan in self._store.list(PLANS)
            if plan.get("status") == PENDING
        ]

    def _run(self, plan: dict[str, Any], on_step: StepListener) -> dict[str, Any]:
        approval = plan.get("approval")
        if approval and approval.get("state") != "approved":
            # Cannot happen through execute or approve; refuse rather than trust that.
            raise RuntimeError(f"{plan['id']} needs approval and has none")
        flow = WORKFLOWS[plan["workflow"]]
        ctx = StepContext(
            plan_id=plan["id"],
            session_id=plan.get("session_id"),
            slots=plan["slots"],
            today=self.today(),
            deps=self._deps,
            refs={},
        )
        results: list[dict[str, Any]] = []
        failed = degraded = False
        for planned in plan["steps"]:
            name = planned["name"]
            if failed:
                results.append({"step": name, "status": "skipped"})
                continue
            on_step({"plan_id": plan["id"], "step": name, "status": "started"})
            result = self._attempt(ctx, flow, name)
            results.append(result)
            if result["status"] == "done":
                if result.get("ref"):
                    ctx.refs[name] = result["ref"]
                degraded = degraded or bool(result.get("degraded"))
            elif flow.steps[name].critical:
                failed = True
                self._compensate(ctx, flow, results)
                for undone in results:
                    if undone["status"] == "compensated":
                        on_step({"plan_id": plan["id"], **_public(undone)})
            else:
                degraded = True
                self._note_on_ticket(ctx, f"{planned['summary']}: {result['detail']}.")
            on_step({"plan_id": plan["id"], **_public(results[-1])})
        status = FAILED if failed else PARTIAL if degraded else DONE
        plan.update(
            status=status,
            results=results,
            say=flow.summarise(plan["slots"], results, status),
            finished_at=self._clock().isoformat(),
        )
        self._store.put(PLANS, plan["id"], plan)
        return self.outcome(plan)

    def _attempt(self, ctx: StepContext, flow: Workflow, name: str) -> dict[str, Any]:
        """Run one step, retrying errors worth retrying. Never raises."""
        key = step_key(ctx.plan_id, name)
        for attempt in range(len(RETRY_DELAYS) + 1):
            self.audit.record(ctx.plan_id, "step_attempt", step=name, idempotency_key=key)
            try:
                result = self._once(key, name, lambda: flow.steps[name].run(ctx))
            except StepFailed as exc:
                return self._step_failed(ctx, name, key, str(exc))
            except Exception as exc:
                if _retryable(exc) and attempt < len(RETRY_DELAYS):
                    self._sleep(RETRY_DELAYS[attempt])
                    continue
                # The detail can name files or the cloud project: it stays in the log.
                logger.exception("step %s of %s failed", name, ctx.plan_id)
                return self._step_failed(ctx, name, key, "it could not be completed")
            self.audit.record(
                ctx.plan_id,
                "notified" if name == "notify_clinic" else "step_done",
                step=name,
                idempotency_key=key,
                outcome_ref=result.get("ref"),
                kb_sources=result.get("kb_sources"),
            )
            return {"step": name, "status": "done", **result}
        raise AssertionError("unreachable")  # the last attempt always returns

    def _step_failed(self, ctx: StepContext, name: str, key: str, why: str) -> dict[str, Any]:
        self.audit.record(ctx.plan_id, "step_failed", step=name, idempotency_key=key, detail=why)
        return {"step": name, "status": "failed", "detail": why}

    def _once(self, key: str, step: str, run: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Run a write at most once per key; a repeat gets the first run's stored result."""
        saved = self._store.get(OPERATIONS, key)
        if saved is not None:
            return saved["result"]
        result = run()
        record = {"step": step, "result": result, "created_at": self._clock().isoformat()}
        if not self._store.create(OPERATIONS, key, record):
            saved = self._store.get(OPERATIONS, key)
            return saved["result"] if saved else result
        return result

    def _compensate(self, ctx: StepContext, flow: Workflow, results: list[dict[str, Any]]) -> None:
        """Undo the completed steps, newest first, after a critical step failed."""
        for result in reversed(results):
            undo = flow.steps[result["step"]].undo
            if result["status"] != "done" or undo is None or not result.get("ref"):
                continue
            try:
                undo(ctx, result["ref"])
            except Exception:
                # Keep undoing the rest; this one needs a person and is in the audit log.
                logger.exception("could not undo %s of %s", result["step"], ctx.plan_id)
                self.audit.record(
                    ctx.plan_id, "step_failed", step=result["step"], detail="undo failed"
                )
                continue
            result["status"] = "compensated"
            self.audit.record(
                ctx.plan_id, "compensated", step=result["step"], outcome_ref=result["ref"]
            )

    def _note_on_ticket(self, ctx: StepContext, note: str) -> None:
        """Forward recovery: the ticket carries what still has to be done by a person."""
        if ticket_id := ctx.refs.get("create_ticket"):
            try:
                self._deps.tickets.update_ticket(ticket_id, note=f"Not done, {note}")
            except Exception:
                logger.exception("could not add a note to %s", ticket_id)

    # -- single-record workflows (ticket, fault) ---------------------------

    def check_single(self, workflow: str, slots: dict[str, Any], session_id: str) -> Prepared:
        """Validate a ticket or plain fault log before it is proposed. Writes nothing."""
        return WORKFLOWS[workflow].prepare(slots, self._deps, self.today(), session_id)

    def run_single(self, workflow: str, slots: dict[str, Any], session_id: str) -> dict[str, Any]:
        """Save a confirmed ticket or fault through the engine and return the record.

        The idempotency key is the session plus the exact details, so confirming the same
        ticket twice in one session gives back the first ticket instead of raising a
        second one. The result has "duplicate": True in that case.
        """
        key = digest({"session": session_id, "workflow": workflow, "slots": _user_slots(slots)})
        saved = self._store.get(OPERATIONS, key)
        if saved is not None:
            return {**saved["result"], "duplicate": True}
        flow = WORKFLOWS[workflow]
        plan = self._new_plan(workflow, session_id)
        prepared = flow.prepare(_user_slots(slots), self._deps, self.today(), session_id)
        if not prepared.ready:
            raise StepFailed("the details did not pass the checks")
        self._store_proposal(plan, prepared)
        outcome = self.execute(plan["id"], confirmation="confirmed in the session")
        result = outcome["results"][0]
        if result["status"] != "done":
            raise StepFailed(result.get("detail") or "it could not be saved")
        stored = self._store.get(OPERATIONS, step_key(plan["id"], result["step"]))
        record = {"record": (stored or {}).get("result", {}).get("record"), "plan_id": plan["id"]}
        self._store.create(OPERATIONS, key, {"step": workflow, "result": record})
        return record

    # -- cancel, status ----------------------------------------------------

    def cancel(
        self, plan_id: str, *, session_id: str | None, actor: Actor | None = None
    ) -> dict[str, Any]:
        """Drop a plan that has not run. A plan that has run keeps its outcome.

        A plan can be dropped from the session that made it; from any other session only
        by a dispatcher or supervisor. A plan waiting for approval can be withdrawn too,
        unless an approver has already decided.
        """
        who = actor or self.actor
        with self._lock(plan_id):
            plan = self._store.get(PLANS, plan_id)
            own = plan is not None and plan.get("session_id") == session_id
            if plan is None or not (own or may_cancel_for_others(who)):
                raise LookupError(f"no plan {plan_id}")
            withdrawn = {"decision": "withdrawn", "by": who.as_record()}
            if plan["status"] in (COLLECTING, AWAITING, REFUSED) or (
                plan["status"] == PENDING and self._store.create(DECISIONS, plan_id, withdrawn)
            ):
                plan.update(status=CANCELLED, hash="")
                self._store.put(PLANS, plan_id, plan)
                self.audit.record(
                    plan_id, "cancelled", session_id=session_id, actor=who.id, role=who.role
                )
            return {"plan_id": plan_id, "status": plan["status"]}

    # -- later work: holds that run out, messages waiting to go ------------

    def sweep(self) -> dict[str, list[str]]:
        """Release part holds that have run out and try to send the queued messages.

        Safe to call as often as wanted, from more than one process: each expiry and each
        send attempt is claimed with `create`, so it is done once. "Now" is the engine's
        clock. Returns the ids it touched, by what happened to them.
        """
        expired = [record["id"] for record in self.ops.expire_holds()]
        report: dict[str, list[str]] = {
            "holds_expired": expired,
            "messages_sent": [],
            "messages_retrying": [],
            "messages_failed": [],
        }
        for row in self.ops.send_pending(self._sender):
            kind = {"sent": "messages_sent", "failed": "messages_failed"}.get(
                row["status"], "messages_retrying"
            )
            report[kind].append(row["id"])
            if row.get("plan_id") and row["status"] in ("sent", "failed"):
                self.audit.record(
                    row["plan_id"],
                    f"message_{row['status']}",
                    step="notify_clinic",
                    outcome_ref=row["id"],
                    detail=row.get("sent_via") or row.get("last_error"),
                )
        return report

    def _hold_expired(self, record: dict[str, Any]) -> None:
        """Called by the mock stock system for each hold it releases because it ran out."""
        note = (
            f"Reservation {record['id']} for {record['part']} ran out after {HOLD_HOURS} "
            "hours and the part went back into stock. Reserve it again if it is still needed."
        )
        try:
            if record.get("ticket_id"):
                self._deps.tickets.update_ticket(record["ticket_id"], note=note)
            if record.get("plan_id"):
                self.audit.record(
                    record["plan_id"], "hold_expired", step="reserve_part", outcome_ref=record["id"]
                )
        except Exception:
            # The hold is released either way; the note is for people.
            logger.exception("could not record the expiry of %s", record["id"])

    def get(self, plan_id: str) -> dict[str, Any] | None:
        return self._store.get(PLANS, plan_id)

    def outcome(self, plan: dict[str, Any]) -> dict[str, Any]:
        """A plan as `execute_plan` reports it."""
        return {
            "plan_id": plan["id"],
            "status": plan["status"],
            "results": [_public(result) for result in plan.get("results", [])],
            "say": plan.get("say", ""),
        }

    def status(self, ref: str) -> dict[str, Any] | None:
        """{kind, ref, status, summary} for a ticket, fault, plan, reservation, visit,
        message, return, pickup or order id. None if there is no such record."""
        ref = ref.strip().upper()
        prefix = ref.partition("-")[0]
        tickets = self._deps.tickets
        if prefix == "TKT" and (ticket := tickets.get_ticket(ref)):
            return _status("ticket", ticket.id, ticket.status, ticket.summary)
        if prefix == "FLT" and (fault := tickets.get_fault(ref)):
            summary = f"{fault.device_id}: {fault.description}"
            return _status("fault", fault.id, fault.status, summary)
        if prefix == "PLN" and (plan := self._store.get(PLANS, ref)):
            summary = plan.get("say") or plan.get("readback") or plan["workflow"]
            return _status("plan", ref, plan["status"], summary)
        if found := self.ops.record(ref):
            kind, record = found
            return _status(kind, ref, record["status"], _summary(kind, record))
        return None

    # -- helpers -----------------------------------------------------------

    def _new_plan(
        self, workflow: str, session_id: str | None, actor: Actor | None = None
    ) -> dict[str, Any]:
        plan = {
            "workflow": workflow,
            "session_id": session_id,
            "actor": (actor or self.actor).as_record(),
            "slots": {},
            "status": COLLECTING,
            "hash": "",
            "created_at": self._clock().isoformat(),
        }
        plan["id"] = create_numbered(self._store, PLANS, "PLN", plan)
        return plan

    def _own_plan(
        self, plan_id: str | None, session_id: str | None, workflow: str
    ) -> dict[str, Any] | None:
        plan = self._store.get(PLANS, plan_id.strip().upper()) if plan_id else None
        if plan is None or plan.get("session_id") != session_id or plan["workflow"] != workflow:
            return None
        # A plan that has run, or is with an approver, is history: a new request with its
        # id starts a new plan.
        return None if plan["status"] in FROZEN else plan

    def _lock(self, plan_id: str) -> threading.Lock:
        """One lock per plan, so two calls for the same plan in this process take turns."""
        with self._locks_guard:
            return self._locks.setdefault(plan_id, threading.Lock())


def _user_slots(slots: dict[str, Any]) -> dict[str, Any]:
    """The slots the user gave, without the values the engine derived (leading underscore)."""
    return {key: value for key, value in slots.items() if not key.startswith("_")}


def _changed(stored: dict[str, Any], given: dict[str, Any], names: tuple[str, ...]) -> bool:
    """True if a newly given value for one of `names` differs from the one on the plan."""
    return any(
        name in given and compact(str(given[name])) != compact(str(stored.get(name, "")))
        for name in names
    )


def _public(result: dict[str, Any]) -> dict[str, Any]:
    """A step result as the model and the browser see it: no stored record, no internals."""
    return {
        key: result[key]
        for key in ("step", "status", "ref", "detail", "degraded")
        if result.get(key)
    }


def _actor_of(plan: dict[str, Any]) -> Actor:
    """Who asked for the plan. Plans stored before actors were recorded count as the demo
    requester, the only requester there was."""
    stored = plan.get("actor")
    return Actor(**stored) if stored else demo_requester()


def _summary(kind: str, record: dict[str, Any]) -> str:
    if kind == "return":
        return f"{record['serial']}: {record['decision']}"
    if kind == "order":
        return f"{record['clinic']}: total {record['total_inr']:,} rupees before delivery and taxes"
    return str(record.get("window") or record.get("part") or record.get("template") or "")


def _status(kind: str, ref: str, status: str, summary: str) -> dict[str, Any]:
    return {"kind": kind, "ref": ref, "status": status, "summary": summary}
