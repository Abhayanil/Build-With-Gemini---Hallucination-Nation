"""Read-only REST routes for plans, their audit trail, approvals and the outbox.

Every route here is a GET. There is deliberately no route that executes a plan, and none
that approves one:

- a plan runs only through the voice session, where the confirmation gate has seen the
  user agree;
- an approval makes a waiting plan run, and the app has no sign-in, so an approve route
  would let anyone who can reach the site run it. Approvals are given on the server
  instead (see approvals.py). `GET /api/approvals` only shows what is waiting.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status

from voice_agent.workflows.catalog import describe
from voice_agent.workflows.engine import PlanEngine
from voice_agent.workflows.roles import DEMO_APPROVER

IDENTITY_NOTE = (
    "Demo identities: there is no sign-in, so the requester and approver names are "
    "placeholders, not checked people."
)


def build_workflow_router(engine: PlanEngine) -> APIRouter:
    # Sync routes, like the ticketing ones: FastAPI runs them in its threadpool.
    router = APIRouter(prefix="/api", tags=["workflows"])

    @router.get("/plans/{plan_id}")
    def get_plan(plan_id: str) -> dict[str, Any]:
        plan = engine.get(plan_id)
        if plan is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Plan {plan_id} not found")
        return plan

    @router.get("/audit")
    def audit(plan_id: str) -> dict[str, Any]:
        """A plan's events, oldest first, and whether its hash chain is intact."""
        events = engine.audit.events(plan_id)
        if not events:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No audit events for {plan_id}")
        return {"plan_id": plan_id, "intact": engine.audit.verify(plan_id), "events": events}

    @router.get("/status/{ref}")
    def get_status(ref: str) -> dict[str, Any]:
        found = engine.status(ref)
        if found is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{ref} not found")
        return found

    @router.get("/approvals")
    def approvals() -> dict[str, Any]:
        """The plans waiting for an approver. Showing them is all this route does."""
        return {
            "identity_verified": False,
            "note": IDENTITY_NOTE,
            "approver": DEMO_APPROVER.as_record(),
            "pending": engine.pending_approvals(),
        }

    @router.get("/outbox")
    def outbox() -> dict[str, Any]:
        """Messages to clinics: queued, sent or failed. The demo sender sends nothing."""
        # This route is open to anyone who can reach the site, so the number is masked.
        return {
            "messages": [
                {**row, "to": "..." + str(row.get("to", ""))[-2:]} for row in engine.ops.outbox()
            ]
        }

    @router.get("/workflows")
    def workflows() -> dict[str, Any]:
        """Each workflow's slots and steps, and which steps are critical or can be undone."""
        return {"workflows": describe()}

    return router
