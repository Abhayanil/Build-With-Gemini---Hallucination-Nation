"""Indian number, date and fiscal-year conventions -> plain values.

Used twice by the structurer: to read the source text when facts are checked against it
("Rs 1.45 lakh" supports 145000, not 1.45), and to tidy what the model or an uploaded
entries file proposes ("1,45,000" -> 145000, "05/10/2026" -> 2026-10-05).

Rules:
  * lakh / lac = 100,000; crore / cr = 10,000,000; thousand = 1,000.
  * Digit grouping is ignored: "1,45,000" and "145,000" are both 145000.
  * Numeric dates are day first: 05/10/2026 is 5 October 2026. A date that only works
    month first (10/25/2026) is not guessed: it is left alone and fails validation.
  * Fiscal year runs 1 April to 31 March. "FY 2026-27" is 2026-04-01 to 2027-03-31;
    a single year names the year it ends in ("FY27" is the same year).
    Quarters: Q1 Apr-Jun, Q2 Jul-Sep, Q3 Oct-Dec, Q4 Jan-Mar.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

_POWER = {"thousand": 3, "lakh": 5, "lac": 5, "crore": 7, "cr": 7}
_MULT = r"lakhs?|lacs?|crores?|cr|thousand"
_NUM = r"\d+(?:,\d+)*(?:\.\d+)?"
_CUR = r"(?:₹|rs\.?|inr|rupees?)"

_AMOUNT = re.compile(rf"(?<![A-Za-z\d])({_NUM})(?:\s*({_MULT})\b)?", re.I)
_WHOLE_AMOUNT = re.compile(rf"^\s*{_CUR}?\s*({_NUM})\s*({_MULT})?\s*{_CUR}?\s*(?:/-)?\s*$", re.I)
_UNIT_MULT = re.compile(rf"\b({_MULT})\b", re.I)
NUMERIC_KEY = re.compile(r"(_inr|_months|_days|_years|_hours|_percent|_g|_kg|_inches|_units|_devices)$"
                         r"|^leads$|price|amount")

_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_ISO = r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"
_DMY = r"(?<!\d)(\d{1,2})(?P<sep>[/.-])(\d{1,2})(?P=sep)(\d{4})(?!\d)"
_D_MON_Y = rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON},?\s+(\d{{4}})(?!\d)"
_MON_D_Y = rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})(?!\d)"
_DATE = re.compile(f"{_ISO}|{_DMY}|{_D_MON_Y}|{_MON_D_Y}", re.I)
_FY = re.compile(r"(?:\bQ([1-4])\s*,?\s*(?:of\s+)?)?\b(?:FY|fiscal year|financial year)\s*'?(\d{4}|\d{2})"
                 r"(?:\s*[-/–]\s*(\d{4}|\d{2}))?(?!\d)(?:\s*,?\s*Q([1-4])\b)?", re.I)


def _scaled(number: str, mult: str | None) -> Decimal:
    value = Decimal(number.replace(",", ""))
    if mult:
        word = mult.lower()
        value = value.scaleb(_POWER[word if word in _POWER else word.rstrip("s")])
    return value


def _plain(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def parse_amount(text: str) -> int | float | None:
    """A string that is one amount ("Rs 1.45 lakh", "1,45,000", "₹38,000/-") -> number, else None."""
    m = _WHOLE_AMOUNT.match(text)
    return _plain(_scaled(m.group(1), m.group(2))) if m else None


def amounts(text: str) -> set[float]:
    """Every number stated in running text, with lakh/crore applied. Dates and list markers
    ("1)" anywhere, "2." at the start of a line) are not numbers."""
    text = _DATE.sub(" ", text)
    out = set()
    for m in _AMOUNT.finditer(text):
        rest = text[m.end():m.end() + 2]
        line_start = not text[text.rfind("\n", 0, m.start()) + 1:m.start()].strip(" \t-*")
        if rest[:1] == ")" or (line_start and not m.group(2) and re.match(r"\.(\s|$)", rest)):
            continue
        out.add(float(_scaled(m.group(1), m.group(2))))
    return out


def _date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _from_match(m: re.Match) -> date | None:
    g = m.groups()
    if g[0]:  # ISO
        return _date(int(g[0]), int(g[1]), int(g[2]))
    if g[3]:  # day first
        return _date(int(g[6]), int(g[5]), int(g[3]))
    if g[7]:  # 5 Oct 2026
        return _date(int(g[9]), _MONTHS[g[8].lower()], int(g[7]))
    return _date(int(g[12]), _MONTHS[g[10].lower()], int(g[11]))  # October 5, 2026


def parse_date(text: str) -> date | None:
    """A string that is one date -> date. Numeric dates are read day first."""
    m = _DATE.fullmatch(text.strip())
    return _from_match(m) if m else None


def dates_in(text: str) -> set[date]:
    """Every date written in running text (numeric dates read day first)."""
    return {d for m in _DATE.finditer(text) if (d := _from_match(m))}


def fiscal_year(text: str) -> tuple[date, date] | None:
    """"FY 2026-27", "FY27", "Q1 FY 2026-27" -> (first day, last day), else None."""
    m = _FY.search(text)
    if not m:
        return None
    q1, a, b, q2 = m.groups()

    def full(y: str) -> int:
        return int(y) if len(y) == 4 else 2000 + int(y)

    if b:
        start = full(a)
        if (start + 1) % 100 != int(b) % 100:
            return None
    else:
        start = full(a) - 1
    q = int(q1 or q2 or 0)
    if not q:
        return date(start, 4, 1), date(start + 1, 3, 31)
    first = date(start + (q == 4), (3 * q + 1) % 12, 1)  # Q1 Apr, Q2 Jul, Q3 Oct, Q4 Jan
    nxt = date(first.year + (first.month == 10), (first.month + 3) % 12, 1)
    return first, nxt - timedelta(days=1)


def normalize_item(item: dict) -> list[str]:
    """Tidy one proposed entry in place. Returns a note for the reviewer per change made."""
    notes, eid = [], item.get("id", "entry")
    for field, end in (("effective_from", False), ("effective_to", True)):
        v = item.get(field)
        if isinstance(v, str) and v.strip() == "":
            item[field] = None
        elif isinstance(v, str) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.strip()):
            d = parse_date(v) or (fy[end] if (fy := fiscal_year(v)) else None)
            if d:
                item[field] = d.isoformat()
                notes.append(f"{eid}: {field} was written as {v.strip()!r}; read as {d.isoformat()} "
                             "(day first, fiscal year April to March)")
    for f in item.get("facts") or []:
        if not isinstance(f, dict) or isinstance(f.get("value"), bool):
            continue
        key, v, unit = str(f.get("key", "")), f.get("value"), f.get("unit")
        if isinstance(unit, str) and not unit.strip():
            f["unit"] = unit = None
        if isinstance(v, str) and NUMERIC_KEY.search(key) and (n := parse_amount(v)) is not None:
            f["value"] = n
            if str(n) != v.strip():
                notes.append(f"{eid}: {key} was written as {v.strip()!r}; stored as {n}")
        elif isinstance(v, (int, float)) and isinstance(unit, str) and (m := _UNIT_MULT.search(unit)):
            f["value"] = n = _plain(_scaled(str(v), m.group(1)))
            f["unit"] = _UNIT_MULT.sub("", unit).strip() or ("INR" if key.endswith("_inr") else None)
            notes.append(f"{eid}: {key} was written as {v} {unit.strip()}; stored as {n}")
    return notes
