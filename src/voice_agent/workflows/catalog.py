"""Every workflow the engine can run, by name."""

from __future__ import annotations

from typing import Any

from voice_agent.workflows.registry import FAULT, FAULT_TO_VISIT, TICKET, Workflow
from voice_agent.workflows.reorder import CONSUMABLES_REORDER
from voice_agent.workflows.rma import RMA

WORKFLOWS: dict[str, Workflow] = {
    w.name: w for w in (FAULT_TO_VISIT, RMA, CONSUMABLES_REORDER, TICKET, FAULT)
}
# The workflows the Live model may start with propose_plan. Tickets and plain fault logs
# keep their own two tools, so there is one way to ask for each thing.
MODEL_WORKFLOWS = ("fault_to_visit", "rma", "consumables_reorder")


def describe() -> list[dict[str, Any]]:
    """Each workflow's slots and steps, for people reading the system (see router.py)."""
    return [
        {
            "workflow": flow.name,
            "model_may_start": flow.name in MODEL_WORKFLOWS,
            "slots": list(flow.slot_names),
            "steps": [
                {
                    "name": name,
                    "critical": step.critical,
                    "can_be_undone": step.undo is not None,
                }
                for name, step in flow.steps.items()
            ],
        }
        for flow in WORKFLOWS.values()
    ]
