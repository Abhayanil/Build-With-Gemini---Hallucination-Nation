"""The approver's interface: list, approve or decline the plans waiting for sign-off.

    uv run python -m voice_agent.workflows.approvals list
    uv run python -m voice_agent.workflows.approvals approve PLN-0007 --note "ok"
    uv run python -m voice_agent.workflows.approvals decline PLN-0007 --reason "too many"

THIS IS NOT ACCESS CONTROL. The app has no sign-in, so every decision made here is
recorded under one placeholder, the demo approver ("demo-supervisor"), with
`identity_verified: false` in the audit log. Whoever can run this command on the server,
with the server's access to its database, can approve. It is a command and not a web route
on purpose: an approval makes a plan run, and a public approve route would let anyone who
can open the site run plans.

What is enforced, by the engine and not by this file: only a plan that is waiting for
approval can be decided, it gets exactly one decision, the approver's role must be
supervisor and the approver cannot be the requester. The plan reached "waiting" only
after the voice session's confirmation gate saw the user agree to it.

Approving runs the plan's steps in this process, against the same database as the app.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from voice_agent.workflows.engine import ApprovalError, PlanEngine
from voice_agent.workflows.roles import DEMO_APPROVER

BANNER = (
    "Demo approver identity: acting as 'demo-supervisor'. Nobody is signed in and this "
    "is not access control."
)


def run(engine: PlanEngine, argv: Sequence[str]) -> tuple[int, dict[str, Any]]:
    """Carry out one command. Returns (exit code, what to print)."""
    parser = argparse.ArgumentParser(prog="approvals", description=BANNER)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show the plans waiting for approval")
    approve = commands.add_parser("approve", help="approve a waiting plan; it then runs")
    approve.add_argument("plan_id")
    approve.add_argument("--note", default="")
    decline = commands.add_parser("decline", help="decline a waiting plan; nothing runs")
    decline.add_argument("plan_id")
    decline.add_argument("--reason", default="")
    args = parser.parse_args(argv)

    if args.command == "list":
        return 0, {"pending": engine.pending_approvals()}
    plan_id = args.plan_id.strip().upper()
    try:
        if args.command == "approve":
            return 0, engine.approve(plan_id, approver=DEMO_APPROVER, note=args.note)
        return 0, engine.decline(plan_id, approver=DEMO_APPROVER, reason=args.reason)
    except LookupError:
        return 1, {"error": f"There is no plan {plan_id}."}
    except (ApprovalError, PermissionError) as exc:
        return 1, {"error": str(exc)}


def main() -> None:
    from voice_agent.config import get_settings
    from voice_agent.ticketing import build_ticket_store
    from voice_agent.workflows import build_plan_engine

    print(BANNER, file=sys.stderr)
    settings = get_settings()
    engine = build_plan_engine(settings, build_ticket_store(settings))
    code, result = run(engine, sys.argv[1:])
    print(json.dumps(result, indent=2))
    sys.exit(code)


if __name__ == "__main__":
    main()
