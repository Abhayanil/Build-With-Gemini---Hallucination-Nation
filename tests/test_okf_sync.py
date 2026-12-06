"""The OKF knowledge base and the agent's knowledge must never drift apart."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

from voice_agent.kb import load_entries

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("sync_okf", ROOT / "scripts" / "sync_okf.py")
sync_okf = importlib.util.module_from_spec(_spec)
sys.modules["sync_okf"] = sync_okf
_spec.loader.exec_module(sync_okf)

OKF_ENTRY = """\
---
id: {id}
type: pricing_scheme
title: Quokka list price
entity: quokka
status: {status}
version: 2
effective_from: '2026-10-01'
effective_to: '2026-12-31'
owner: Commercial Operations
source:
  doc: inbox/price-list.md
  section: Price table
{approved_by}facts:
- key: list_price_inr
  value: 38000
  unit: INR
- key: in_stock
  value: true
  provenance: inferred
---

# Quokka list price

The Quokka costs Rs 38,000.
"""


def write_okf(kb: Path, entry_id: str = "price-quokka", status: str = "approved") -> Path:
    file = kb / "pricing_scheme" / f"{entry_id}.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    approved_by = "approved_by: a.reviewer\n" if status == "approved" else ""
    file.write_text(
        OKF_ENTRY.format(id=entry_id, status=status, approved_by=approved_by), encoding="utf-8"
    )
    return file


def dirs(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "okf-poc" / "kb", tmp_path / "knowledge"


def test_the_repository_is_in_step() -> None:
    """Fails when okf-poc/kb changed without re-running scripts/sync_okf.py, or when a
    generated agent entry was edited by hand."""
    writes, deletes, problems = sync_okf.plan(sync_okf.OKF_KB, sync_okf.KNOWLEDGE)

    assert problems == []
    assert [path.name for path in writes] == [], "run: uv run python scripts/sync_okf.py"
    assert [path.name for path in deletes] == [], "run: uv run python scripts/sync_okf.py"


def test_an_okf_entry_becomes_a_valid_agent_entry_with_exact_facts(tmp_path: Path) -> None:
    okf_kb, knowledge = dirs(tmp_path)
    write_okf(okf_kb)

    assert sync_okf.main(["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)]) == 0

    entries, errors = load_entries(knowledge)
    assert errors == []
    (entry,) = entries
    assert entry.path == "knowledge/entries/pricing/price-quokka.md"
    assert (entry.id, entry.version, entry.status.value) == ("price-quokka", "2.0.0", "approved")
    assert (entry.effective_from, entry.effective_to) == ("2026-10-01", "2026-12-31")
    assert entry.approved_by == "a.reviewer" and entry.owner == "Commercial Operations"
    assert entry.source_ref == "inbox/price-list.md#Price table"
    # The entry says what it is about, then the prose without its title line, and every
    # fact is written out exactly.
    assert entry.body.startswith("About: quokka\n\nThe Quokka costs Rs 38,000.")
    # The same facts as typed values, for the index: a number stays a number.
    assert entry.facts == {"list_price_inr": 38000, "in_stock": True}
    assert entry.fact_units == {"list_price_inr": "INR"}
    # Not approved through the approval step, so the date falls back to its first day.
    assert entry.updated == "2026-10-01"
    assert "- list price inr (list_price_inr): 38000 INR" in entry.body
    assert "- in stock (in_stock): true [inferred]" in entry.body
    assert "- valid until: 2026-12-31" in entry.body
    # A second run has nothing to do.
    assert sync_okf.plan(okf_kb, knowledge) == ({}, [], [])


def test_check_reports_drift_without_changing_anything(tmp_path: Path, capsys) -> None:
    okf_kb, knowledge = dirs(tmp_path)
    okf_file = write_okf(okf_kb)
    args = ["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)]
    assert sync_okf.main([*args, "--check"]) == 1  # nothing exported yet
    assert not knowledge.exists()

    sync_okf.main(args)
    assert sync_okf.main([*args, "--check"]) == 0

    # The OKF price changes: the agent's copy is now stale until the next sync.
    okf_file.write_text(okf_file.read_text().replace("38000", "41500"), encoding="utf-8")
    capsys.readouterr()
    assert sync_okf.main([*args, "--check"]) == 1
    assert "differs: knowledge/entries/pricing/price-quokka.md" in capsys.readouterr().out

    # A hand edit to the generated file is drift too.
    sync_okf.main(args)
    agent_file = knowledge / "entries" / "pricing" / "price-quokka.md"
    agent_file.write_text(agent_file.read_text().replace("41500", "39999"), encoding="utf-8")
    assert sync_okf.main([*args, "--check"]) == 1
    sync_okf.main(args)
    assert "39999" not in agent_file.read_text()


def test_removed_okf_entries_are_removed_and_hand_written_entries_are_kept(tmp_path: Path) -> None:
    okf_kb, knowledge = dirs(tmp_path)
    okf_file = write_okf(okf_kb)
    args = ["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)]
    sync_okf.main(args)
    hand_written = knowledge / "entries" / "policy" / "team-note.md"
    hand_written.parent.mkdir(parents=True)
    hand_written.write_text("---\nid: team-note\n---\n\nWritten by the team.\n", encoding="utf-8")

    okf_file.unlink()
    assert sync_okf.main(args) == 0

    assert not (knowledge / "entries" / "pricing" / "price-quokka.md").exists()
    assert hand_written.exists()


def test_statuses_that_must_not_be_served_stay_unserved(tmp_path: Path) -> None:
    okf_kb, knowledge = dirs(tmp_path)
    write_okf(okf_kb, "price-draft", status="draft")
    write_okf(okf_kb, "price-superseded", status="superseded")

    sync_okf.main(["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)])

    entries, errors = load_entries(knowledge)
    assert errors == []
    assert {entry.id: entry.status.value for entry in entries} == {
        "price-draft": "draft",
        "price-superseded": "retired",
    }


def test_an_id_shared_with_a_hand_written_entry_blocks_the_sync(tmp_path: Path, capsys) -> None:
    okf_kb, knowledge = dirs(tmp_path)
    write_okf(okf_kb)
    clash = knowledge / "entries" / "pricing" / "price-quokka.md"
    clash.parent.mkdir(parents=True)
    clash.write_text("---\nid: price-quokka\n---\n\nHand-written.\n", encoding="utf-8")

    assert sync_okf.main(["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)]) == 1

    assert "a hand-written entry already uses this id" in capsys.readouterr().out
    assert clash.read_text().endswith("Hand-written.\n")


def test_facts_are_exported_as_typed_values_with_their_effective_window(tmp_path: Path) -> None:
    import json

    okf_kb, knowledge = dirs(tmp_path)
    write_okf(okf_kb)
    write_okf(okf_kb, "price-old", status="superseded")
    args = ["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)]

    assert sync_okf.main(args) == 0

    facts_file = knowledge / "compiled" / "facts.json"
    old, current = json.loads(facts_file.read_text(encoding="utf-8"))  # sorted by id
    assert current == {
        "entry_id": "price-quokka",
        "version": "2.0.0",
        "title": "Quokka list price",
        "type": "pricing_scheme",
        "entity": "quokka",
        "status": "approved",
        "effective_from": "2026-10-01",
        "effective_to": "2026-12-31",
        "facts": {"list_price_inr": 38000, "in_stock": True},
    }
    assert (old["entry_id"], old["status"]) == ("price-old", "retired")
    # A hand edit to the export is drift, like a hand edit to a generated entry.
    facts_file.write_text(facts_file.read_text().replace("38000", "1"), encoding="utf-8")
    assert sync_okf.main([*args, "--check"]) == 1
    assert sync_okf.main(args) == 0 and "38000" in facts_file.read_text()


def test_the_next_day_the_served_entries_change_is_reported(tmp_path: Path, capsys) -> None:
    okf_kb, knowledge = dirs(tmp_path)
    write_okf(okf_kb)  # approved, in force 2026-10-01 to 2026-12-31
    write_okf(okf_kb, "price-draft", status="draft")
    entries = [sync_okf.load_entry(file) for file in sorted(okf_kb.rglob("*.md"))]

    # Before it starts, the next change is its first day; while in force, the day after its last.
    assert sync_okf.next_boundary(entries, date(2026, 9, 1)) == (
        date(2026, 10, 1),
        ["price-quokka"],
    )
    assert sync_okf.next_boundary(entries, date(2026, 12, 31)) == (
        date(2027, 1, 1),
        ["price-quokka"],
    )
    # Once it has ended nothing more changes, and a draft never counts.
    assert sync_okf.next_boundary(entries, date(2027, 1, 1)) is None

    args = ["--okf-kb", str(okf_kb), "--knowledge", str(knowledge), "--today", "2026-12-06"]
    assert sync_okf.main(args) == 0
    assert "Next change in what is served: 2027-01-01 (price-quokka)" in capsys.readouterr().out


def test_the_approval_day_and_the_source_page_are_carried_over(tmp_path: Path) -> None:
    okf_kb, knowledge = dirs(tmp_path)
    file = write_okf(okf_kb)
    text = file.read_text(encoding="utf-8")
    text = text.replace(
        "approved_by: a.reviewer\n", "approved_by: a.reviewer\napproved_on: '2026-09-24'\n"
    )
    text = text.replace("  section: Price table\n", "  section: Price table\n  page: 3\n")
    file.write_text(text, encoding="utf-8")

    assert sync_okf.main(["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)]) == 0

    (entry,) = load_entries(knowledge)[0]
    assert entry.updated == "2026-09-24"  # the day it was approved, not its first day in force
    assert entry.effective_from == "2026-10-01"
    assert entry.source_ref == "inbox/price-list.md#Price table (page 3)"


def test_search_returns_only_approved_okf_entries(tmp_path: Path) -> None:
    """Drafts, superseded and deprecated entries are written out, but never indexed or served."""
    from voice_agent.kb import HashingEmbedder, LocalKnowledgeBase

    okf_kb, knowledge = dirs(tmp_path)
    for status in ("approved", "draft", "superseded", "deprecated"):
        write_okf(okf_kb, f"price-{status}", status=status)
    assert sync_okf.main(["--okf-kb", str(okf_kb), "--knowledge", str(knowledge)]) == 0
    assert len(load_entries(knowledge)[0]) == 4

    kb = LocalKnowledgeBase(knowledge, tmp_path / "data", HashingEmbedder())
    assert kb.rebuild_index()[0] == 1

    # Every entry has the same text, so each would match equally if it were indexed.
    for whole in (False, True):
        hits = kb.search(
            "Quokka list price", top_k=50, whole_entries=whole, as_of=date(2026, 12, 6)
        )
        assert {hit.entry_id for hit in hits} == {"price-approved"}
        assert hits[0].facts["list_price_inr"] == 38000
