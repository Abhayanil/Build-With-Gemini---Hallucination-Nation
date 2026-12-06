"""Read-only REST routes for plans and their audit trail.

There is deliberately no route that executes a plan: a plan runs only through the voice
session, where the confirmation gate has seen the user agree.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status

from voice_agent.workflows.engine import PlanEngine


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

    return router
