"""Mock operations systems: the asset register, parts stock, engineer diary and outbox.

These stand in for the real systems a service desk would call. They are mocks, but they
keep the promises a real one must: a part unit or an engineer slot can be held by only one
caller, however many try at once, and every hold can be released again (which is what the
workflow engine does when a later step fails).

All records live in the `DocStore`, so they persist the same way on SQLite and Firestore.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from voice_agent.workflows.docstore import DocStore, create_numbered
from voice_agent.workflows.entitlement import Asset
from voice_agent.workflows.slots import VisitWindow

ASSETS, CLINICS, STOCK = "assets", "clinics", "stock"
UNIT_HOLDS, RESERVATIONS = "unit_holds", "reservations"
SLOT_CLAIMS, VISITS, OUTBOX = "slot_claims", "visits", "outbox"

HOLD_HOURS = 72  # recorded on the reservation; nothing expires holds in this mock
# The two visit windows of a working day, written the way they are spoken.
HALVES = {"morning": "10 to 12", "afternoon": "2 to 4"}
# How far ahead the diary is searched when no response time is promised. An engine
# setting, not a promise to the customer.
DEFAULT_HORIZON_DAYS = 7


class Clinic(BaseModel):
    id: str
    name: str
    phone: str
    region: str


class Slot(BaseModel):
    id: str
    engineer: str
    day: date
    half: str

    @property
    def spoken(self) -> str:
        return f"{self.day:%A} {self.day.day} {self.day:%B} {self.half}, {HALVES[self.half]}"


class OpsBackends:
    def __init__(self, store: DocStore) -> None:
        self._store = store
        self._seeded = False

    # -- asset register ----------------------------------------------------

    def asset(self, serial: str) -> Asset | None:
        self._seed()
        fields = self._store.get(ASSETS, serial)
        return Asset.model_validate(fields) if fields else None

    def serials(self) -> list[str]:
        self._seed()
        return [serial for serial, _ in self._store.list(ASSETS)]

    def clinic(self, clinic_id: str) -> Clinic | None:
        self._seed()
        fields = self._store.get(CLINICS, clinic_id)
        return Clinic.model_validate(fields) if fields else None

    # -- parts -------------------------------------------------------------

    def reserve_part(self, part: str, ticket_id: str, *, near: str) -> dict[str, Any]:
        """Hold one unit of a part for a ticket, from the depot nearest the clinic first.

        Each unit in stock is a numbered hold document; `create` on it succeeds for exactly
        one caller, so stock cannot be promised twice. With no unit free anywhere the
        reservation is recorded as a backorder.
        """
        self._seed()
        depots = [
            (fields["depot"], int(fields["on_hand"]))
            for _, fields in self._store.list(STOCK)
            if fields["part"] == part
        ]
        depots.sort(key=lambda item: item[0] != near)  # the clinic's own depot first
        record = {"part": part, "qty": 1, "ticket_id": ticket_id, "depot": None, "unit": None}
        record["status"] = "backorder"
        for depot, on_hand in depots:
            unit = self._hold_unit(part, depot, on_hand, ticket_id)
            if unit is not None:
                expires = datetime.now(UTC) + timedelta(hours=HOLD_HOURS)
                record.update(status="held", depot=depot, unit=unit, expires_at=expires.isoformat())
                break
        record["id"] = create_numbered(self._store, RESERVATIONS, "RSV", record)
        return record

    def _hold_unit(self, part: str, depot: str, on_hand: int, ticket_id: str) -> str | None:
        for number in range(1, on_hand + 1):
            unit = f"{part}_{depot}_{number}"
            if self._store.create(UNIT_HOLDS, unit, {"ticket_id": ticket_id}):
                return unit
        return None

    def release_reservation(self, reservation_id: str) -> None:
        record = self._store.get(RESERVATIONS, reservation_id)
        if record is None or record["status"] == "released":
            return
        if record.get("unit"):
            self._store.delete(UNIT_HOLDS, record["unit"])
        self._store.put(RESERVATIONS, reservation_id, {**record, "status": "released"})

    # -- engineer diary ----------------------------------------------------

    def free_slots(
        self, region: str, *, today: date, deadline: date, wanted: VisitWindow | None = None
    ) -> list[Slot]:
        """Free visit slots in a region, soonest first, up to and including `deadline`.

        The diary is not stored: every engineer has a morning and an afternoon slot each
        working day (Monday to Saturday), and a slot is taken if a claim document exists
        for it. If the user's preferred day or half-day has a free slot, those come first.
        """
        self._seed()
        engineers = [
            name for name, fields in self._store.list("engineers") if fields["region"] == region
        ]
        slots: list[Slot] = []
        day = today + timedelta(days=1)  # nobody is dispatched for the same day
        while day <= deadline:
            if day.weekday() != 6:  # Sunday
                for half in HALVES:
                    for engineer in engineers:
                        slot_id = f"{engineer}_{day.isoformat()}_{half}"
                        if self._store.get(SLOT_CLAIMS, slot_id) is None:
                            slots.append(Slot(id=slot_id, engineer=engineer, day=day, half=half))
            day += timedelta(days=1)
        if wanted is not None:
            slots.sort(
                key=lambda slot: (
                    wanted.day is not None and slot.day != wanted.day,
                    wanted.half is not None and slot.half != wanted.half,
                )
            )
        return slots

    def book_visit(self, ticket_id: str, candidates: list[Slot]) -> dict[str, Any] | None:
        """Claim the first candidate slot still free. None if every one has been taken."""
        for slot in candidates:
            if self._store.create(SLOT_CLAIMS, slot.id, {"ticket_id": ticket_id}):
                record = {
                    "ticket_id": ticket_id,
                    "slot_id": slot.id,
                    "engineer": slot.engineer,
                    "window": slot.spoken,
                    "status": "booked",
                }
                record["id"] = create_numbered(self._store, VISITS, "VIS", record)
                return record
        return None

    def cancel_visit(self, visit_id: str) -> None:
        record = self._store.get(VISITS, visit_id)
        if record is None or record["status"] == "cancelled":
            return
        self._store.delete(SLOT_CLAIMS, record["slot_id"])  # the slot is free again
        self._store.put(VISITS, visit_id, {**record, "status": "cancelled"})

    # -- outbox ------------------------------------------------------------

    def queue_message(self, to: str, template: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Queue an SMS to the clinic. Nothing is sent: a worker would drain the outbox."""
        record = {
            "channel": "sms",
            "to": to,
            "template": template,
            "payload": payload,
            "status": "queued",
            "created_at": datetime.now(UTC).isoformat(),
        }
        record["id"] = create_numbered(self._store, OUTBOX, "NTF", record)
        return record

    # -- lookups -----------------------------------------------------------

    def record(self, ref: str) -> tuple[str, dict[str, Any]] | None:
        """(kind, record) for a reservation, visit or message id, or None."""
        kinds = {"RSV": ("reservation", RESERVATIONS), "VIS": ("visit", VISITS)}
        kinds["NTF"] = ("message", OUTBOX)
        kind = kinds.get(ref.partition("-")[0])
        fields = self._store.get(kind[1], ref) if kind else None
        return (kind[0], fields) if kind and fields else None  # type: ignore[index]

    # -- demo data ---------------------------------------------------------

    def _seed(self) -> None:
        """Load the demo register the first time it is needed, if the store has none.

        Done lazily so that starting the app never writes to Firestore, and with `create`
        so that two instances seeding at once end with one copy.
        """
        if self._seeded:
            return
        self._seeded = True
        if self._store.get(ASSETS, DEMO_ASSETS[0]["serial"]) is not None:
            return
        for asset in DEMO_ASSETS:
            self._store.create(ASSETS, asset["serial"], asset)
        for clinic in DEMO_CLINICS:
            self._store.create(CLINICS, clinic["id"], clinic)
        for part, depot, on_hand in DEMO_STOCK:
            fields = {"part": part, "depot": depot, "on_hand": on_hand}
            self._store.create(STOCK, f"{part}_{depot}", fields)
        for engineer, region in DEMO_ENGINEERS:
            self._store.create("engineers", engineer, {"region": region})


# Fictional clinics and devices for the demo. Dates are chosen so the register holds one
# device of each kind: in warranty, battery-only expired, on each plan year, out of
# everything, beyond the free travel radius, and in a region with no engineer.
DEMO_CLINICS: list[dict[str, Any]] = [
    {"id": "CLN-001", "name": "Sharma Clinic", "phone": "+91-00000-00101", "region": "hubli"},
    {"id": "CLN-002", "name": "Asha Nursing Home", "phone": "+91-00000-00102", "region": "blr"},
    {"id": "CLN-003", "name": "Gadag Rural Clinic", "phone": "+91-00000-00103", "region": "gadag"},
]
DEMO_ASSETS: list[dict[str, Any]] = [
    {
        "serial": "P12-483901",
        "model": "pulsekit-p12",
        "clinic_id": "CLN-001",
        "invoice_date": "2025-03-14",
        "delivery_date": "2025-03-17",
        "plan": "plus",
        "plan_start": "2026-02-01",
        "distance_km": 32,
    },
    {
        "serial": "P12-483915",
        "model": "pulsekit-p12",
        "clinic_id": "CLN-001",
        "invoice_date": "2026-06-10",
        "delivery_date": "2026-06-12",
        "distance_km": 32,
    },
    {
        "serial": "P12-520044",
        "model": "pulsekit-p12",
        "clinic_id": "CLN-002",
        "invoice_date": "2025-06-20",
        "delivery_date": "2025-06-23",
        "plan": "plus",
        "plan_start": "2026-11-10",
        "distance_km": 12,
        "metro": True,
    },
    {
        "serial": "P12-610233",
        "model": "pulsekit-p12",
        "clinic_id": "CLN-003",
        "invoice_date": "2024-01-20",
        "delivery_date": "2024-01-24",
        "subsidy": True,
        "distance_km": 74,
    },
    {
        "serial": "VE3-100245",
        "model": "vireo-ecg-3",
        "clinic_id": "CLN-002",
        "invoice_date": "2026-09-12",
        "delivery_date": "2026-09-15",
        "distance_km": 12,
        "metro": True,
    },
    {
        "serial": "VE3-100388",
        "model": "vireo-ecg-3",
        "clinic_id": "CLN-002",
        "invoice_date": "2026-10-20",
        "delivery_date": "2026-10-22",
        "distance_km": 12,
        "metro": True,
    },
]
DEMO_STOCK = [
    ("BP-52", "hubli", 2),
    ("BP-52", "blr", 5),
    ("PC-10", "hubli", 0),
    ("PC-10", "blr", 3),
]
DEMO_ENGINEERS = [("eng-ravi", "hubli"), ("eng-meena", "blr"), ("eng-arun", "blr")]
