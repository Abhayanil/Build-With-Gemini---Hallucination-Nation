"""A plan engine on in-memory stores with a clock the test can move."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from voice_agent.ticketing import SqliteTicketStore
from voice_agent.workflows.backends import Sender, demo_sender
from voice_agent.workflows.docstore import SqliteDocStore
from voice_agent.workflows.engine import PlanEngine
from voice_agent.workflows.facts import load_facts
from voice_agent.workflows.roles import Actor

KNOWLEDGE = Path(__file__).resolve().parents[2] / "knowledge"
NOON = datetime(2026, 12, 6, 6, 30, tzinfo=UTC)  # Sunday 6 December 2026, midday in India


class Rig:
    def __init__(self, *, actor: Actor | None = None, sender: Sender = demo_sender) -> None:
        self.now = NOON
        self.tickets = SqliteTicketStore()
        self.store = SqliteDocStore()
        self.engine = PlanEngine(
            self.tickets,
            self.store,
            load_facts(KNOWLEDGE),
            clock=lambda: self.now,
            sleep=lambda _seconds: None,
            actor=actor,
            sender=sender,
        )

    def wait(self, **delta: float) -> None:
        self.now += timedelta(**delta)

    def ready(self, workflow: str, slots: dict[str, Any], session: str = "s1") -> dict[str, Any]:
        view = self.engine.propose(workflow, slots, session_id=session)
        assert view["status"] == "awaiting_confirmation", view
        return view

    def run(self, workflow: str, slots: dict[str, Any]) -> dict[str, Any]:
        """Propose and execute, as if the confirmation gate had seen the user's yes."""
        return self.engine.execute(self.ready(workflow, slots)["plan_id"], confirmation="yes")

    def count(self, collection: str) -> int:
        return len(self.store.list(collection))

    def events(self, plan_id: str) -> list[str]:
        return [event["event"] for event in self.engine.audit.events(plan_id)]


def statuses(outcome: dict[str, Any]) -> dict[str, str]:
    return {result["step"]: result["status"] for result in outcome["results"]}
