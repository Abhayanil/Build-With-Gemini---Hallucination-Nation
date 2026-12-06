"""Typed facts from the knowledge base, for code that has to decide something exactly.

The spoken answers come from prose passages. A decision such as "is this battery still
under warranty" must not: it needs the number, the entry and version the number came from,
and the dates that version applies to. Those come from two files:

- `knowledge/compiled/facts.json`, written by `scripts/sync_okf.py` from the OKF knowledge
  base. It is the source of truth for every entry OKF holds.
- `facts_seed.json` next to this module, written by hand. It mirrors the numbers in the
  team's hand-written entries (the PulseKit P12 ones), which have no structured facts yet.
  `tests/workflows/test_facts.py` fails if a seed record's version or numbers drift from
  the entry it mirrors. When an entry moves into OKF, delete its seed record.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

SEED_FILE = Path(__file__).with_name("facts_seed.json")
COMPILED_FILE = Path("compiled") / "facts.json"  # under the knowledge directory


class SourceRef(BaseModel):
    """The entry and version a decision rests on, shown to the user and kept in the audit log."""

    entry_id: str
    version: str
    title: str

    @property
    def cite(self) -> str:
        return f"{self.entry_id}@{self.version}"


class FactRecord(BaseModel):
    entry_id: str
    version: str
    title: str
    type: str = Field(description="warranty, service_plan, troubleshooting, consumables, ...")
    entity: str = Field(description="The product the facts are about, e.g. 'pulsekit-p12'")
    status: str = "approved"
    effective_from: date | None = None
    effective_to: date | None = None
    facts: dict[str, Any] = Field(default_factory=dict)

    def in_force(self, as_of: date) -> bool:
        """The serving rule of the OKF knowledge base (okf.serving.eligible), reproduced.

        Approved, and `as_of` inside the effective window. An unset end means no end. An
        unset start (seed records only) means the entry has always applied.
        """
        if self.status != "approved":
            return False
        if self.effective_from is not None and self.effective_from > as_of:
            return False
        return self.effective_to is None or as_of <= self.effective_to

    @property
    def source(self) -> SourceRef:
        return SourceRef(entry_id=self.entry_id, version=self.version, title=self.title)


class FactBook:
    """Every fact record, with the lookups the workflows need."""

    def __init__(self, records: list[FactRecord]) -> None:
        self.records = records

    def terms(self, kind: str, entity: str, as_of: date) -> FactRecord | None:
        """The record of this type for this product that was in force on `as_of`.

        If two overlap, the one that started later wins, as a newer price list would.
        """
        matches = [
            record
            for record in self.records
            if record.type == kind and record.entity == entity and record.in_force(as_of)
        ]
        return max(matches, key=lambda r: r.effective_from or date.min, default=None)

    def fault_codes(self, as_of: date) -> dict[str, FactRecord]:
        """Known fault codes, written as the knowledge base writes them ("E-204", "E21")."""
        return {
            str(record.facts["fault_code"]): record
            for record in self.records
            if record.type == "troubleshooting"
            and record.in_force(as_of)
            and record.facts.get("fault_code")
        }

    def parts(self, as_of: date) -> dict[str, tuple[FactRecord, int]]:
        """Part number to (the record that prices it, price in rupees)."""
        priced: dict[str, tuple[FactRecord, int]] = {}
        for record in self.records:
            if record.type != "consumables" or not record.in_force(as_of):
                continue
            for key, value in record.facts.items():
                if key.startswith("price_inr_"):
                    priced[key.removeprefix("price_inr_")] = (record, int(value))
        return priced


def compact(code: str) -> str:
    """A code with only its letters and digits, upper-cased: "e 204" and "E-204" both give
    "E204". Used to compare what was heard with what is on record."""
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def load_facts(knowledge_dir: Path | None = None) -> FactBook:
    """Read the seed and, if there is one, the compiled OKF export.

    A compiled record replaces a seed record with the same entry id: once OKF holds an
    entry, OKF is its source of truth.
    """
    records = {record.entry_id: record for record in _read(SEED_FILE)}
    if knowledge_dir is not None and (knowledge_dir / COMPILED_FILE).is_file():
        for record in _read(knowledge_dir / COMPILED_FILE):
            records[record.entry_id] = record
    return FactBook(list(records.values()))


def _read(file: Path) -> list[FactRecord]:
    return [FactRecord.model_validate(item) for item in json.loads(file.read_text("utf-8"))]
