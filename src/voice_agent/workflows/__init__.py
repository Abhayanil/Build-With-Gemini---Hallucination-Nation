"""Deterministic workflows: plans, entitlement, slot checks, mock operations, audit log."""

from voice_agent.config import Settings
from voice_agent.contracts import TicketStore
from voice_agent.workflows.docstore import build_doc_store
from voice_agent.workflows.engine import PlanEngine
from voice_agent.workflows.facts import load_facts
from voice_agent.workflows.router import build_workflow_router

__all__ = ["PlanEngine", "build_plan_engine", "build_workflow_router"]


def build_plan_engine(settings: Settings, tickets: TicketStore) -> PlanEngine:
    """The plan engine for these settings, on the same storage backend as the tickets."""
    return PlanEngine(tickets, build_doc_store(settings), load_facts(settings.knowledge_dir))
