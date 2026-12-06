"""Create-only audit log for workflow plans.

Every event of a plan (proposed or refused, confirmed, sent for approval, approved or
declined, each step attempted, done, failed or undone, and later a part hold running out
or the clinic's message being sent) is one document. This class has no way to change or delete an event, and each event
carries a hash of the one before it, so an edited or removed event breaks the chain and
`verify` reports it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from voice_agent.workflows.docstore import DocStore

AUDIT = "audit"
_MAX_EVENTS = 999  # per plan; ids are "<plan>-001" to "<plan>-999"


def digest(value: Any) -> str:
    """sha256 of a JSON value written one fixed way, so equal values give equal hashes."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(
        self, store: DocStore, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._store = store
        self._clock = clock

    def record(self, plan_id: str, event: str, **fields: Any) -> dict[str, Any]:
        """Append an event to the plan's chain and return it.

        The event's id is the next number for the plan and is written with `create`. If
        another writer took that number first, the chain is read again and the event goes
        after theirs, so no event is lost or overwritten.
        """
        chain = self.events(plan_id)
        for _ in range(_MAX_EVENTS):
            entry = {
                "event_id": f"{plan_id}-{len(chain) + 1:03d}",
                "ts": self._clock().isoformat(),
                "plan_id": plan_id,
                "event": event,
                **{key: value for key, value in fields.items() if value is not None},
                "prev_hash": chain[-1]["hash"] if chain else "",
            }
            entry["hash"] = digest(entry)
            if self._store.create(AUDIT, entry["event_id"], entry):
                return entry
            chain = self.events(plan_id)
        raise RuntimeError(f"could not append to the audit log of {plan_id}")

    def events(self, plan_id: str) -> list[dict[str, Any]]:
        """The plan's events, oldest first."""
        events: list[dict[str, Any]] = []
        while (entry := self._store.get(AUDIT, f"{plan_id}-{len(events) + 1:03d}")) is not None:
            events.append(entry)
        return events

    def verify(self, plan_id: str) -> bool:
        """True if no event of the plan has been changed, reordered or removed from the middle.

        Removing the newest events cannot be seen from the chain alone; that would need
        the latest hash kept somewhere else as well.
        """
        events = self.events(plan_id)
        stored = [doc for _, doc in self._store.list(AUDIT) if doc.get("plan_id") == plan_id]
        if len(stored) != len(events):
            return False  # a gap: an event in the middle is missing
        previous = ""
        for entry in events:
            body = {key: value for key, value in entry.items() if key != "hash"}
            if entry.get("prev_hash") != previous or digest(body) != entry.get("hash"):
                return False
            previous = entry["hash"]
        return True
