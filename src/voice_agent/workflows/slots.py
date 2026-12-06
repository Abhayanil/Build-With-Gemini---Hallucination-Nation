"""Checking what the model heard before it is acted on, and how to say it back.

Serial numbers and fault codes are spoken in noisy clinics and arrive through speech
recognition, so they are never trusted as heard. Each one is normalised, checked against
what is on record, and, if it does not match, returned with the closest records so the
agent can ask "did you mean ...?" instead of logging a fault against a device that does
not exist.
"""

from __future__ import annotations

import difflib
import re
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from voice_agent.workflows.facts import compact

# Serial formats per product line: a model prefix and six digits, written "P12-483901".
# These formats belong to the mock asset register; a real one would supply its own.
SERIAL_PREFIXES = ("P12", "CP3", "CP12", "CH")  # PulseKit P12; Cardiora Pulse-3, Pulse-12, Hub
SERIAL_DIGITS = 6
_SERIAL = re.compile(rf"^({'|'.join(SERIAL_PREFIXES)})(\d{{{SERIAL_DIGITS}}})$")
SERIAL_HINT = "A serial is a model prefix and six digits, for example P12-483901."

# How far a heard serial may be from a registered one and still be offered as "did you
# mean": two wrong digits. More than that is a different device, not a mishearing.
MAX_WRONG_DIGITS = 2

RepeatStyle = Literal["digits_grouped", "spell", "plain"]


class SlotCheck(BaseModel):
    """The outcome of checking one heard value."""

    value: str | None = Field(description="The value to use, written the standard way")
    candidates: list[str] = Field(default_factory=list)
    registered: bool = Field(default=True, description="False if valid but not on record")

    @property
    def ok(self) -> bool:
        return self.value is not None


def normalise_serial(heard: str) -> str | None:
    """ "p12 4839 01" and "P12-483901" both become "P12-483901"; None if it is not a serial."""
    match = _SERIAL.match(compact(heard))
    return f"{match.group(1)}-{match.group(2)}" if match else None


def check_serial(heard: str, registered: list[str], *, must_be_registered: bool) -> SlotCheck:
    """Check a heard serial against the asset register.

    A serial on the register passes. One that is not, but is within two digits of a
    registered serial, is refused with those serials as candidates: that is almost always
    a misheard digit. A well-formed serial with nothing close to it passes only when
    `must_be_registered` is false (a plain fault log), and is marked as not registered.
    """
    serial = normalise_serial(heard)
    if serial is None:
        loose = difflib.get_close_matches(compact(heard), [compact(s) for s in registered], n=3)
        return SlotCheck(value=None, candidates=[s for s in registered if compact(s) in loose])
    if serial in registered:
        return SlotCheck(value=serial)
    near = sorted(
        (wrong, other)
        for other in registered
        if (wrong := _wrong_digits(serial, other)) is not None and wrong <= MAX_WRONG_DIGITS
    )
    if near or must_be_registered:
        return SlotCheck(value=None, candidates=[other for _, other in near[:3]])
    return SlotCheck(value=serial, registered=False)


def _wrong_digits(serial: str, other: str) -> int | None:
    """How many characters differ, or None if the two are not the same product line."""
    if len(serial) != len(other) or serial.split("-")[0] != other.split("-")[0]:
        return None
    return sum(1 for a, b in zip(serial, other, strict=True) if a != b)


def check_fault_code(heard: str, known: list[str]) -> SlotCheck:
    """Match a heard fault code ("e 204", "E204") to a code in the knowledge base."""
    by_compact = {compact(code): code for code in known}
    wanted = compact(heard)
    if wanted in by_compact:
        return SlotCheck(value=by_compact[wanted])
    close = difflib.get_close_matches(wanted, list(by_compact), n=3, cutoff=0.5)
    return SlotCheck(value=None, candidates=[by_compact[code] for code in close])


def say_grouped(value: str) -> str:
    """A code written the way it should be read aloud: in short groups, never as one number.

    "P12-483901" becomes "P12, 48, 39, 01" and "E-204" becomes "E, 2 0 4". Long digit runs
    go in pairs, which is how people read a serial to each other; short ones digit by digit.
    """
    groups: list[str] = []
    for index, segment in enumerate(part for part in re.split(r"[-\s]+", value) if part):
        if index == 0 or not segment.isdigit():
            groups.append(segment)
        elif len(segment) >= 4 and len(segment) % 2 == 0:
            groups.extend(segment[i : i + 2] for i in range(0, len(segment), 2))
        else:
            groups.append(" ".join(segment))
    return ", ".join(groups)


class VisitWindow(BaseModel):
    """When the user would like the engineer: a day, a half of the day, both or neither."""

    day: date | None = None
    half: Literal["morning", "afternoon"] | None = None


_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
WINDOW_HINT = ["today", "tomorrow", "morning", "afternoon", "a date such as 2026-12-09"]


def parse_window(heard: str, *, today: date) -> VisitWindow | None:
    """Read "tomorrow morning", "2026-12-09" or "afternoon". None if nothing is recognised."""
    text = heard.casefold()
    day: date | None = None
    if match := _ISO_DATE.search(text):
        try:
            day = date.fromisoformat(match.group(0))
        except ValueError:
            return None
    elif "tomorrow" in text:
        day = today + timedelta(days=1)
    elif "today" in text:
        day = today
    half: Any = next((word for word in ("morning", "afternoon") if word in text), None)
    if day is None and half is None:
        return None
    return VisitWindow(day=day, half=half)
