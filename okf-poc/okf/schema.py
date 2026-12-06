"""Entry schema. One entry = one markdown file: YAML frontmatter + markdown body.

Design rules (see docs/ARCHITECTURE.md):
  * Exact values (prices, months, codes) live in `facts`, never only in prose.
  * Agents may only ever produce status=draft. `approved` needs `approved_by`,
    which is set by the human merge process, never by an agent.
  * Time-based change uses effective windows; corrections use status=superseded.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ID_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"


class EntryType(str, Enum):
    product_spec = "product_spec"
    pricing_scheme = "pricing_scheme"
    troubleshooting = "troubleshooting"
    warranty = "warranty"


class Status(str, Enum):
    draft = "draft"
    approved = "approved"
    superseded = "superseded"  # replaced as a correction; never served
    deprecated = "deprecated"  # withdrawn; never served


class Provenance(str, Enum):
    extracted = "extracted"  # stated in the source document
    inferred = "inferred"  # derived by the agent; reviewers must check


class RelationKind(str, Enum):
    supersedes = "supersedes"
    applies_to = "applies_to"
    related = "related"


class SourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc: str = Field(min_length=1, description="Path or id of the source document")
    section: str | None = None
    page: int | None = Field(default=None, ge=1)


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    value: Union[bool, int, float, str]
    unit: str | None = None
    provenance: Provenance = Provenance.extracted


class Relation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: RelationKind
    target: str = Field(pattern=ID_PATTERN)


# Fact keys every entry of a type must carry.
REQUIRED_FACTS: dict[EntryType, set[str]] = {
    EntryType.product_spec: {"category"},
    EntryType.pricing_scheme: set(),  # price entries need list_price_inr, schemes need scheme_name
    EntryType.troubleshooting: {"fault_code", "escalate_to_service"},
    EntryType.warranty: {"warranty_months"},
}


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ID_PATTERN)
    type: EntryType
    title: str = Field(min_length=3)
    entity: str = Field(pattern=ID_PATTERN, description="Device or programme this entry is about")
    status: Status = Status.draft
    version: int = Field(default=1, ge=1)
    effective_from: date
    effective_to: date | None = None
    owner: str = Field(min_length=1)
    source: SourceRef
    review_by: date | None = None
    approved_by: str | None = None
    approved_on: date | None = None  # set by the approval step (okf_tools/approve.py)
    languages: list[str] = Field(default_factory=lambda: ["en"])
    relations: list[Relation] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    body: str = ""

    @field_validator("facts")
    @classmethod
    def _unique_fact_keys(cls, v: list[Fact]) -> list[Fact]:
        keys = [f.key for f in v]
        dupes = {k for k in keys if keys.count(k) > 1}
        if dupes:
            raise ValueError(f"duplicate fact keys: {sorted(dupes)}")
        return v

    @model_validator(mode="after")
    def _rules(self) -> "Entry":
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to is before effective_from")
        if self.status == Status.approved and not self.approved_by:
            raise ValueError("status=approved requires approved_by (set by human merge)")
        if self.status == Status.draft and (self.approved_by or self.approved_on):
            raise ValueError("draft entries must not carry approved_by or approved_on")
        if any(r.kind == RelationKind.supersedes and r.target == self.id for r in self.relations):
            raise ValueError("entry cannot supersede itself")
        keys = {f.key for f in self.facts}
        missing = REQUIRED_FACTS[self.type] - keys
        if missing:
            raise ValueError(f"{self.type.value} entry missing required facts: {sorted(missing)}")
        if self.type == EntryType.pricing_scheme and not ({"list_price_inr", "scheme_name"} & keys):
            raise ValueError("pricing_scheme entry needs list_price_inr or scheme_name")
        return self

    def fact(self, key: str):
        for f in self.facts:
            if f.key == key:
                return f.value
        return None


_SLUG = "lowercase letters, digits and hyphens, like vireo-ecg-3"
_DATE = "must be a date written as YYYY-MM-DD"


def _where(loc: tuple) -> str:
    return " ".join(f"#{p + 1}" if isinstance(p, int) else str(p) for p in loc) or "entry"


def _plain(err: dict) -> str:
    kind, ctx, got = err["type"], err.get("ctx") or {}, err.get("input")
    if kind == "missing":
        return "is missing; add it"
    if kind == "extra_forbidden":
        return "is not a field this format knows; remove it or correct the spelling"
    if kind == "string_pattern_mismatch":
        ok = "lowercase letters, digits and underscores, like warranty_months" if err["loc"][-1] == "key" else _SLUG
        return f"must be {ok} (got {got!r})"
    if kind == "enum":
        return f"must be one of: {str(ctx.get('expected', '')).replace(chr(39), '')} (got {got!r})"
    if kind.startswith("date_"):
        return f"{_DATE} (got {got!r})"
    if kind == "string_too_short":
        return "is empty or too short"
    if kind in ("int_parsing", "int_type", "int_from_float"):
        return f"must be a whole number (got {got!r})"
    if kind == "greater_than_equal":
        return f"must be {ctx.get('ge')} or more (got {got!r})"
    if kind in ("string_type", "list_type", "dict_type", "model_type", "model_attributes_type"):
        return f"has the wrong kind of value (got {got!r})"
    return err["msg"].removeprefix("Value error, ")


def plain_errors(exc) -> list[str]:
    """A pydantic ValidationError as short sentences a non-developer can act on: 'field: what to do'."""
    out: list[str] = []
    for err in exc.errors():
        loc = tuple(err["loc"])
        if "value" in loc and loc[0] == "facts" and loc[-1] != "value":  # one line for the value union
            msg = f"{_where(loc[:loc.index('value') + 1])}: must be a number, true/false or text"
        else:
            msg = f"{_where(loc)}: {_plain(err)}"
        if msg not in out:
            out.append(msg)
    return out
