"""The speech recogniser's vocabulary file is generated from the approved knowledge."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "build_vocabulary", ROOT / "scripts" / "build_vocabulary.py"
)
build_vocabulary = importlib.util.module_from_spec(_spec)
sys.modules["build_vocabulary"] = build_vocabulary
_spec.loader.exec_module(build_vocabulary)

ENTRY = """\
---
id: {id}
title: {title}
version: 1.0.0
status: {status}
language: en
category: product
owner: team
{approved_by}updated: 2026-11-01
---

{body}
"""


def write_entry(knowledge: Path, entry_id: str, title: str, body: str, status="approved") -> None:
    file = knowledge / "entries" / "product" / f"{entry_id}.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    approved_by = "approved_by: a.reviewer\n" if status == "approved" else ""
    file.write_text(
        ENTRY.format(id=entry_id, title=title, status=status, approved_by=approved_by, body=body),
        encoding="utf-8",
    )


def test_the_repository_vocabulary_is_in_step() -> None:
    """Fails when the knowledge changed without re-running scripts/build_vocabulary.py."""
    text, errors = build_vocabulary.build(build_vocabulary.KNOWLEDGE)

    assert errors == []
    target = build_vocabulary.KNOWLEDGE / build_vocabulary.FILE_NAME
    assert target.read_text(encoding="utf-8") == text, (
        "run: uv run python scripts/build_vocabulary.py"
    )
    # The names a recogniser has never heard are there, written as the entries write them.
    assert {"Cardiora Pulse-3", "Cardiora Pulse-12", "Cardiora Hub", "E21", "H14"} <= set(
        build_vocabulary.load(target)
    )


def test_codes_acronyms_and_names_are_terms_and_ordinary_words_are_not() -> None:
    text = (
        "Fault E-204 on the Quokka Q7\n"
        "Charge the Quokka Q7 with adapter DA-18M. Unplug the charger first.\n"
        "- Battery life: 18 hours over USB.\n"
        "- The Zentra Care plan starts on 1 January 2027 and costs Rs 4,000.\n"
        "1. Switch the device off.\n"
    )

    terms = build_vocabulary.terms([text])

    assert terms == ["DA-18M", "E-204", "Q7", "Quokka", "Quokka Q7", "USB", "Zentra", "Zentra Care"]


def test_only_approved_entries_feed_the_vocabulary_and_check_reports_drift(
    tmp_path: Path, capsys
) -> None:
    knowledge = tmp_path / "knowledge"
    write_entry(knowledge, "quokka", "Quokka Q7 specifications", "Made for the Quokka Q7.")
    write_entry(knowledge, "secret", "Draft", "About the Zyphor Z9 model.", status="draft")
    args = ["--knowledge", str(knowledge)]

    assert build_vocabulary.main([*args, "--check"]) == 1  # not written yet
    assert not (knowledge / "vocabulary.txt").exists()
    assert build_vocabulary.main(args) == 0
    assert build_vocabulary.load(knowledge / "vocabulary.txt") == ["Q7", "Quokka", "Quokka Q7"]
    assert build_vocabulary.main([*args, "--check"]) == 0

    # A newly approved entry makes the file stale until the script runs again.
    write_entry(knowledge, "zyphor", "Zyphor Z9 specifications", "Made for the Zyphor Z9.")
    capsys.readouterr()
    assert build_vocabulary.main([*args, "--check"]) == 1
    assert "out of step" in capsys.readouterr().out
    assert build_vocabulary.main(args) == 0
    assert "Zyphor Z9" in build_vocabulary.load(knowledge / "vocabulary.txt")
