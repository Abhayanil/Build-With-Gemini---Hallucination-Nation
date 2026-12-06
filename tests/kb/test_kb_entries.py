from __future__ import annotations

from pathlib import Path

from conftest import REPO_KNOWLEDGE, SAMPLE_KNOWLEDGE, WriteEntry

from voice_agent.contracts import EntryStatus
from voice_agent.kb import chunk_entry, load_entries


def test_valid_entry_loads(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    write_entry("good-entry", tags="[warranty, claim]")
    entries, errors = load_entries(knowledge_dir)

    assert errors == []
    (entry,) = entries
    assert entry.id == "good-entry"
    assert entry.status is EntryStatus.APPROVED
    assert entry.version == "1.0.0"
    assert entry.updated == "2026-11-20"
    assert entry.tags == ["warranty", "claim"]
    assert entry.path == "knowledge/entries/product/good-entry.md"
    assert entry.body.startswith("Intro.")


def test_id_must_equal_filename(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    write_entry("some-id", filename="other-name.md")
    entries, errors = load_entries(knowledge_dir)

    assert entries == []
    assert len(errors) == 1
    assert errors[0].startswith("knowledge/entries/product/other-name.md: ")
    assert "must equal the file name" in errors[0]


def test_duplicate_ids_are_reported(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    write_entry("twin", category="product")
    write_entry("twin", category="policy")
    entries, errors = load_entries(knowledge_dir)

    assert len(entries) == 1
    assert len(errors) == 1
    assert "duplicate id 'twin'" in errors[0]


def test_approved_requires_approved_by(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    write_entry("unsigned", approved_by=None)
    write_entry("draft-unsigned", status="draft", approved_by=None)
    entries, errors = load_entries(knowledge_dir)

    assert [entry.id for entry in entries] == ["draft-unsigned"]
    assert len(errors) == 1
    assert "unsigned.md: approved_by is required" in errors[0]


def test_invalid_status_and_version(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    write_entry("bad-status", status="published")
    write_entry("bad-version", version="v2")
    write_entry("short-version", version="1.2")
    _, errors = load_entries(knowledge_dir)

    by_file = {error.split(": ", 1)[0].rsplit("/", 1)[-1]: error for error in errors}
    assert set(by_file) == {"bad-status.md", "bad-version.md", "short-version.md"}
    assert "status" in by_file["bad-status.md"]
    assert "MAJOR.MINOR.PATCH" in by_file["bad-version.md"]
    assert "MAJOR.MINOR.PATCH" in by_file["short-version.md"]


def test_missing_field_missing_front_matter_and_bad_yaml(
    knowledge_dir: Path, write_entry: WriteEntry
) -> None:
    write_entry("no-owner", owner=None)
    write_entry("bad-yaml", title="Fault E-1: unquoted colon")
    (knowledge_dir / "entries" / "product" / "plain.md").write_text("Just text.\n")
    _, errors = load_entries(knowledge_dir)

    by_file = {error.split(": ", 1)[0].rsplit("/", 1)[-1]: error for error in errors}
    assert "owner" in by_file["no-owner.md"]
    assert "invalid YAML" in by_file["bad-yaml.md"]
    assert "missing YAML front matter" in by_file["plain.md"]


def test_category_must_match_folder(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    file = write_entry("misfiled", category="pricing")
    file.rename(knowledge_dir / "entries" / "misfiled.md")
    _, errors = load_entries(knowledge_dir)

    assert len(errors) == 1
    assert "must match the folder" in errors[0]


def test_chunks_split_on_h2_and_keep_title(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    write_entry(
        "chunky",
        body="Preamble.\n\n## First\n\nAlpha.\n\n### Detail\n\nBeta.\n\n## Second\n\nGamma.",
    )
    (entry,) = load_entries(knowledge_dir)[0]
    chunks = chunk_entry(entry)

    assert [chunk.id for chunk in chunks] == ["chunky#0", "chunky#1", "chunky#2"]
    assert all(chunk.text.startswith("# Title of chunky\n\n") for chunk in chunks)
    assert chunks[0].text.endswith("Preamble.")
    assert "## First" in chunks[1].text and "### Detail" in chunks[1].text
    assert "Gamma." in chunks[2].text and "Alpha." not in chunks[2].text
    assert chunks[1].path == entry.path and chunks[1].version == "1.0.0"


def test_body_without_headings_is_one_chunk(knowledge_dir: Path, write_entry: WriteEntry) -> None:
    write_entry("flat", body="Only a paragraph.")
    (entry,) = load_entries(knowledge_dir)[0]

    assert [chunk.text for chunk in chunk_entry(entry)] == ["# Title of flat\n\nOnly a paragraph."]


def test_repository_knowledge_is_valid() -> None:
    entries, errors = load_entries(REPO_KNOWLEDGE)

    assert errors == []
    assert sum(entry.status == EntryStatus.APPROVED for entry in entries) >= 20


def test_sample_knowledge_is_valid() -> None:
    entries, errors = load_entries(SAMPLE_KNOWLEDGE)

    assert errors == []
    statuses = [entry.status for entry in entries]
    assert statuses.count(EntryStatus.APPROVED) >= 8
    assert EntryStatus.DRAFT in statuses and EntryStatus.RETIRED in statuses


def test_source_type_defaults_to_document_and_rejects_unknown_values(knowledge_dir, write_entry):
    write_entry("plain")
    write_entry("from-ticket", source_type="ticket", source_ref="TKT-1")
    write_entry("bad-origin", source_type="email")

    entries, errors = load_entries(knowledge_dir)

    by_id = {entry.id: entry for entry in entries}
    assert by_id["plain"].source_type == "document"
    assert by_id["from-ticket"].source_type == "ticket"
    assert by_id["from-ticket"].source_ref == "TKT-1"
    assert "bad-origin" not in by_id
    assert any("bad-origin" in error and "source_type" in error for error in errors)
