from __future__ import annotations

from datetime import date

import pytest

from voice_agent.workflows.slots import (
    check_fault_code,
    check_serial,
    normalise_serial,
    parse_window,
    say_grouped,
)

REGISTER = ["P12-483901", "P12-483915", "P12-520044", "VE3-100245"]
CODES = ["E-101", "E-204", "E-310", "E21"]


@pytest.mark.parametrize(
    ("heard", "serial"),
    [
        ("P12-483901", "P12-483901"),
        ("p12 4839 01", "P12-483901"),
        ("P 1 2, 4 8 3 9 0 1.", "P12-483901"),
        ("ve3-100245", "VE3-100245"),
        ("P12-4839", None),  # too short
        ("POS-17", None),
        ("483901", None),  # no model prefix
    ],
)
def test_a_serial_is_normalised_or_rejected(heard: str, serial: str | None) -> None:
    assert normalise_serial(heard) == serial


def test_a_registered_serial_passes() -> None:
    check = check_serial("p12 483901", REGISTER, must_be_registered=True)
    assert (check.value, check.registered, check.candidates) == ("P12-483901", True, [])


def test_a_misheard_digit_is_refused_with_the_closest_serials_first() -> None:
    check = check_serial("P12-483907", REGISTER, must_be_registered=False)

    assert not check.ok
    # One digit away from ...01, two from ...15; the other product lines are not offered.
    assert check.candidates == ["P12-483901", "P12-483915"]


def test_an_unknown_serial_passes_only_where_registration_is_optional() -> None:
    far = "P12-999999"
    assert not check_serial(far, REGISTER, must_be_registered=True).ok
    loose = check_serial(far, REGISTER, must_be_registered=False)
    assert loose.value == far and loose.registered is False


def test_something_that_is_not_a_serial_never_passes() -> None:
    check = check_serial("the one in room two", REGISTER, must_be_registered=False)
    assert not check.ok


@pytest.mark.parametrize(
    ("heard", "code"),
    [("E-204", "E-204"), ("e 204", "E-204"), ("E204", "E-204"), ("e-21", "E21")],
)
def test_a_fault_code_is_matched_however_it_was_written(heard: str, code: str) -> None:
    assert check_fault_code(heard, CODES).value == code


def test_an_unknown_fault_code_is_refused_with_close_codes() -> None:
    check = check_fault_code("E-240", CODES)
    assert not check.ok and "E-204" in check.candidates
    assert check_fault_code("banana", CODES).candidates == []


@pytest.mark.parametrize(
    ("value", "spoken"),
    [
        ("P12-483901", "P12, 48, 39, 01"),
        ("VE3-100245", "VE3, 10, 02, 45"),
        ("E-204", "E, 2 0 4"),
        ("TKT-0042", "TKT, 00, 42"),
        ("E21", "E21"),
    ],
)
def test_codes_are_read_back_in_short_groups(value: str, spoken: str) -> None:
    assert say_grouped(value) == spoken


def test_visit_windows() -> None:
    today = date(2026, 12, 6)
    assert parse_window("tomorrow morning", today=today).model_dump() == {
        "day": date(2026, 12, 7),
        "half": "morning",
    }
    assert parse_window("2026-12-09", today=today).day == date(2026, 12, 9)
    assert parse_window("afternoon", today=today).model_dump() == {"day": None, "half": "afternoon"}
    assert parse_window("whenever", today=today) is None
    assert parse_window("2026-13-40", today=today) is None
