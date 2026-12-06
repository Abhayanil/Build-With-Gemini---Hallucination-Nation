from datetime import date

import pytest

from okf_tools.normalize import amounts, dates_in, fiscal_year, normalize_item, parse_amount, parse_date


@pytest.mark.parametrize("text, want", [
    ("Rs 1.45 lakh", 145000), ("Rs. 1.45 Lakhs", 145000), ("1.45 lac", 145000), ("₹1,45,000", 145000),
    ("1,45,000", 145000), ("145,000", 145000), ("INR 38,000/-", 38000), ("2.5 crore", 25000000),
    ("3 cr", 30000000), ("22 thousand", 22000), ("38000", 38000), ("0.5", 0.5), ("1.455 lakh", 145500),
])
def test_parse_amount(text, want):
    got = parse_amount(text)
    assert got == want and type(got) is type(want)


@pytest.mark.parametrize("text", ["E21", "IP54", "12 months", "about 1 lakh", "", "lakh"])
def test_parse_amount_rejects_non_amounts(text):
    assert parse_amount(text) is None


def test_amounts_apply_lakh_and_crore_and_skip_dates_and_markers():
    text = ("Issued 2026-10-01, revised 05/10/2026.\n"
            "The ECG-12 costs Rs 1.45 lakh. The Link costs 22,000. Fleet deals start at 2 crores.\n"
            "Steps: 1) Hold the button for 10 seconds 2) Restart.\n"
            "1. First item\n- 2. Second item\n"
            "Error E21 on the ECG-3. Warranty is 12.")
    got = amounts(text)
    assert {145000.0, 22000.0, 20000000.0, 10.0, 12.0, 3.0} <= got
    assert 1.45 not in got  # the reported bug: "Rs 1.45 lakh" read as 1.45
    assert not got & {1.0, 2.0, 2026.0, 5.0, 21.0}  # dates, step markers and code digits


def test_a_number_at_the_end_of_a_sentence_counts():
    assert 38000.0 in amounts("The list price is 38,000. Tax is extra.")


@pytest.mark.parametrize("text, want", [
    ("05/10/2026", date(2026, 10, 5)), ("5-10-2026", date(2026, 10, 5)), ("05.10.2026", date(2026, 10, 5)),
    ("2026-10-05", date(2026, 10, 5)), ("5 Oct 2026", date(2026, 10, 5)), ("5th October, 2026", date(2026, 10, 5)),
    ("October 5, 2026", date(2026, 10, 5)), ("25/10/2026", date(2026, 10, 25)),
])
def test_parse_date_is_day_first(text, want):
    assert parse_date(text) == want


@pytest.mark.parametrize("text", ["10/25/2026", "31/02/2026", "5/10-2026", "Q4 2026", "05/10/26", "soon"])
def test_parse_date_does_not_guess(text):
    assert parse_date(text) is None


def test_dates_in_text():
    assert dates_in("Valid 01/04/2026 to 31.03.2027; signed 1st April 2026 (2026-04-01).") == {
        date(2026, 4, 1), date(2027, 3, 31)}


@pytest.mark.parametrize("text, want", [
    ("FY 2026-27", (date(2026, 4, 1), date(2027, 3, 31))),
    ("financial year 2026-2027", (date(2026, 4, 1), date(2027, 3, 31))),
    ("FY27", (date(2026, 4, 1), date(2027, 3, 31))),
    ("FY 2027", (date(2026, 4, 1), date(2027, 3, 31))),
    ("Q1 FY 2026-27", (date(2026, 4, 1), date(2026, 6, 30))),
    ("Q2 FY27", (date(2026, 7, 1), date(2026, 9, 30))),
    ("FY 2026-27 Q3", (date(2026, 10, 1), date(2026, 12, 31))),
    ("Q4 FY 2026-27", (date(2027, 1, 1), date(2027, 3, 31))),
    ("Price list for FY 2026-27, all regions", (date(2026, 4, 1), date(2027, 3, 31))),
])
def test_fiscal_year_runs_april_to_march(text, want):
    assert fiscal_year(text) == want


@pytest.mark.parametrize("text", ["FY 2026-28", "Q4 2026", "2026-27", "nothing"])
def test_fiscal_year_rejects_other_text(text):
    assert fiscal_year(text) is None


def test_normalize_item_fixes_amounts_dates_and_units():
    item = {"id": "price-x-2026", "effective_from": "05/10/2026", "effective_to": "FY 2026-27", "facts": [
        {"key": "list_price_inr", "value": "Rs 1.45 lakh"},
        {"key": "deposit_inr", "value": 2, "unit": "INR crore"},
        {"key": "bulk_price_inr", "value": 1.2, "unit": "lakh"},
        {"key": "warranty_months", "value": "12", "unit": ""},
        {"key": "fault_code", "value": "21"},
        {"key": "meaning", "value": "1 lakh readings stored"},
        {"key": "wifi_supported", "value": True},
    ]}
    notes = normalize_item(item)
    assert (item["effective_from"], item["effective_to"]) == ("2026-10-05", "2027-03-31")
    facts = {f["key"]: (f["value"], f.get("unit")) for f in item["facts"]}
    assert facts == {"list_price_inr": (145000, None), "deposit_inr": (20000000, "INR"),
                     "bulk_price_inr": (120000, "INR"), "warranty_months": (12, None),
                     "fault_code": ("21", None), "meaning": ("1 lakh readings stored", None),
                     "wifi_supported": (True, None)}
    assert len(notes) == 5 and all(n.startswith("price-x-2026: ") for n in notes)  # "12" -> 12 needs no note


def test_normalize_item_leaves_clean_and_unreadable_values_alone():
    item = {"id": "a", "effective_from": "2026-10-05", "effective_to": "",
            "facts": [{"key": "list_price_inr", "value": 145000, "unit": "INR"}]}
    assert normalize_item(item) == [] and item["effective_to"] is None
    bad = {"id": "b", "effective_from": "10/25/2026", "facts": "oops"}
    assert normalize_item(bad) == [] and bad["effective_from"] == "10/25/2026"
