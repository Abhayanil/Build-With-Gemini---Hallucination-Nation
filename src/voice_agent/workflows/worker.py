"""The worker that does a plan's later work: expiring part holds, sending queued messages.

`PlanEngine.sweep` does one pass. This module calls it on a timer inside the app
(`run_sweeper`, started by app.py) and can do a single pass from the command line, for a
scheduler to call where the app only gets CPU while it serves a request:

    uv run python -m voice_agent.workflows.worker

With the default sender no message leaves the server: the pass marks the row "sent" with
`sent_via` saying it was the demo sender.
"""

from __future__ import annotations

import asyncio
import json
import logging

from voice_agent.workflows.engine import PlanEngine

logger = logging.getLogger(__name__)


async def run_sweeper(engine: PlanEngine, interval: float) -> None:
    """Sweep every `interval` seconds until cancelled. A failed pass is logged, not fatal."""
    while True:
        await asyncio.sleep(interval)
        try:
            report = await asyncio.to_thread(engine.sweep)
        except Exception:
            logger.exception("the workflow sweep failed; it will run again")
            continue
        if any(report.values()):
            logger.info("workflow sweep: %s", report)


def main() -> None:
    from voice_agent.config import get_settings
    from voice_agent.ticketing import build_ticket_store
    from voice_agent.workflows import build_plan_engine

    settings = get_settings()
    engine = build_plan_engine(settings, build_ticket_store(settings))
    print(json.dumps(engine.sweep(), indent=2))


if __name__ == "__main__":
    main()
