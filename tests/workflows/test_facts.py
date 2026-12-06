"""Facts used for decisions must match the knowledge entries they come from."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from voice_agent.kb import load_entries
from voice_agent.workflows.facts import COMPILED_FILE, SEED_FILE, load_facts

ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE = ROOT / "knowledge"
# The PulseKit entries the seed mirrors are no longer served (the agent moved to Cardiora
# Health on 2026-12-06); they are kept in the fixed sample knowledge.
SAMPLE_KNOWLEDGE = ROOT / "tests" / "fixtures" / "knowledge"


def test_every_seed_record_mirrors_an_entry_at_the_same_version() -> None:
    """Fails when a hand-written entry changes and the seed was not updated with it."""
    entries, errors = load_entries(SAMPLE_KNOWLEDGE)
    assert errors == []
    by_id = {entry.id: entry for entry in entries}

    for record in json.loads(SEED_FILE.read_text("utf-8")):
        entry = by_id.get(record["entry_id"])
        assert entry is not None, f"{record['entry_id']} has no knowledge entry"
        assert entry.version == record["version"], f"{entry.id}: update the seed to {entry.version}"
        assert entry.title == record["title"]
        # Every number in the seed is a number the entry itself states.
        for key, value in record["facts"].items():
            if isinstance(value, int) and not isinstance(value, bool):
                assert str(value) in entry.body or f"{value:,}" in entry.body, (
                    f"{entry.id}: {key}={value} is not in the entry text"
                )


def test_no_seed_record_duplicates_an_okf_entry() -> None:
    """OKF is the source of truth for the entries it holds; the seed is only for the rest."""
    seed = {record["entry_id"] for record in json.loads(SEED_FILE.read_text("utf-8"))}
    compiled = {
        record["entry_id"] for record in json.loads((KNOWLEDGE / COMPILED_FILE).read_text("utf-8"))
    }
    assert seed & compiled == set()


def test_warranty_terms_follow_the_invoice_date_across_a_policy_change() -> None:
    facts = load_facts(KNOWLEDGE)

    before = facts.terms("warranty", "cardiora-pulse-3", date(2026, 10, 31))
    after = facts.terms("warranty", "cardiora-pulse-3", date(2026, 11, 1))

    assert (before.entry_id, before.facts["warranty_months"]) == (
        "warranty-cardiora-pulse-3-v1",
        12,
    )
    assert (after.entry_id, after.facts["warranty_months"]) == ("warranty-cardiora-pulse-3-v2", 18)
    assert after.source.cite == "warranty-cardiora-pulse-3-v2@1.0.0"
    assert facts.terms("warranty", "cardiora-pulse-3", date(2025, 12, 31)) is None


def test_service_plan_terms_follow_the_plan_start_date() -> None:
    facts = load_facts(KNOWLEDGE)

    assert facts.terms("service_plan", "pulsekit-p12", date(2026, 10, 31)).entry_id == (
        "service-plans-2025"
    )
    assert facts.terms("service_plan", "pulsekit-p12", date(2026, 11, 1)).entry_id == (
        "service-plans-2026"
    )


def test_fault_codes_and_part_prices_come_from_both_files() -> None:
    facts = load_facts(KNOWLEDGE)
    today = date(2026, 12, 6)

    codes = facts.fault_codes(today)
    assert {
        "E-101",
        "E-204",
        "E-310",
        "E21",
        "E34",
        "E47",
        "E52",
        "E11",
        "E62",
        "H14",
        "H29",
    } <= set(codes)
    assert "E-415" not in codes  # its entry is still a draft
    record, price = facts.parts(today)["BP-52"]
    assert (record.entry_id, price) == ("pulsekit-p12-consumables", 2900)


def test_without_a_knowledge_directory_only_the_seed_is_loaded() -> None:
    assert "E21" not in load_facts(None).fault_codes(date(2026, 12, 6))


def test_a_compiled_record_replaces_a_seed_record_with_the_same_id(tmp_path: Path) -> None:
    compiled = tmp_path / COMPILED_FILE
    compiled.parent.mkdir(parents=True)
    record = {
        "entry_id": "warranty-policy",
        "version": "3.0.0",
        "title": "PulseKit P12 warranty policy",
        "type": "warranty",
        "entity": "pulsekit-p12",
        "status": "approved",
        "effective_from": "2026-01-01",
        "effective_to": None,
        "facts": {"warranty_months": 36},
    }
    compiled.write_text(json.dumps([record]), encoding="utf-8")

    terms = load_facts(tmp_path).terms("warranty", "pulsekit-p12", date(2026, 6, 1))

    assert (terms.version, terms.facts["warranty_months"]) == ("3.0.0", 36)


def test_a_record_that_is_not_approved_is_never_in_force() -> None:
    facts = load_facts(KNOWLEDGE)
    record = facts.terms("warranty", "pulsekit-p12", date(2026, 1, 1))
    retired = record.model_copy(update={"status": "retired"})
    assert record.in_force(date(2026, 1, 1)) and not retired.in_force(date(2026, 1, 1))
