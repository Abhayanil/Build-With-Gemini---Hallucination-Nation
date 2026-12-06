"""Deterministic workflows: plans, entitlement, slot checks, mock operations, audit log."""

from voice_agent.config import Settings
from voice_agent.contracts import TicketStore
from voice_agent.workflows.docstore import build_doc_store
from voice_agent.workflows.engine import PlanEngine
from voice_agent.workflows.facts import load_facts
from voice_agent.workflows.roles import demo_requester
from voice_agent.workflows.router import build_workflow_router
from voice_agent.workflows.worker import run_sweeper

__all__ = ["PlanEngine", "build_plan_engine", "build_workflow_router", "run_sweeper"]


def build_plan_engine(settings: Settings, tickets: TicketStore) -> PlanEngine:
    """The plan engine for these settings, on the same storage backend as the tickets.

    Sessions act as the demo requester in the role `DEMO_ACTOR_ROLE` names (there is no
    sign-in to take a real one from; see roles.py).
    """
    return PlanEngine(
        tickets,
        build_doc_store(settings),
        load_facts(settings.knowledge_dir),
        actor=demo_requester(settings.demo_actor_role),
    )
