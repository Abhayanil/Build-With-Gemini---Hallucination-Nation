"""Intake pull requests carry the synced knowledge/ files (issue #47)."""

from __future__ import annotations

import shutil
from pathlib import Path

from voice_agent.config import Settings
from voice_agent.intake import _load_sync, build_intake_app, knowledge_sync

ROOT = Path(__file__).resolve().parents[1]


def repo_copy(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "okf-poc" / "kb", tmp_path / "okf-poc" / "kb")
    shutil.copytree(ROOT / "knowledge", tmp_path / "knowledge")
    return tmp_path


def test_in_step_repository_needs_no_changes(tmp_path: Path) -> None:
    sync = _load_sync()
    assert sync is not None
    assert knowledge_sync(sync)(repo_copy(tmp_path)) == ({}, [], [])


def test_changed_kb_gives_the_knowledge_files_to_write_and_delete(tmp_path: Path) -> None:
    root = repo_copy(tmp_path)
    # An entry no other entry links to, so the rest stays valid without it.
    removed = root / "okf-poc" / "kb" / "troubleshooting" / "ts-cardiora-hub-h14.md"
    removed.unlink()

    writes, deletes, problems = knowledge_sync(_load_sync())(root)

    assert problems == []
    assert "knowledge/compiled/facts.json" in writes
    assert [Path(p).stem for p in deletes] == [removed.stem]
    assert all(p.startswith("knowledge/") for p in [*writes, *deletes])


def test_missing_script_means_no_sync(tmp_path: Path) -> None:
    assert _load_sync(tmp_path / "missing.py") is None


def test_building_intake_turns_the_sync_on() -> None:
    from okf_tools import github_pr

    if build_intake_app(Settings(_env_file=None)) is not None:
        assert github_pr.DERIVE is not None
