"""scripts/build_index.py, run offline against a temporary knowledge folder."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from voice_agent.config import Settings

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("build_index", ROOT / "scripts" / "build_index.py")
build_index = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_index)

ENTRY = """---
id: sample
title: Sample
version: 1.0.0
status: approved
category: product
owner: team
approved_by: a.reviewer
updated: 2026-11-20
---

Text.
"""


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Settings with no Gemini backend, pointing at one valid entry."""
    folder = tmp_path / "knowledge" / "entries" / "product"
    folder.mkdir(parents=True)
    (folder / "sample.md").write_text(ENTRY, encoding="utf-8")
    settings = Settings(
        _env_file=None,
        gemini_api_key="",
        google_genai_use_vertexai=False,
        knowledge_dir=tmp_path / "knowledge",
        data_dir=tmp_path / "data",
    )
    monkeypatch.setattr(build_index, "get_settings", lambda: settings)
    return settings


def test_builds_with_the_offline_embedder_by_default(offline: Settings, capsys) -> None:
    assert build_index.main([]) == 0
    assert "Indexed 1 approved entries" in capsys.readouterr().out
    assert (offline.data_dir / "index").is_dir()


def test_require_gemini_refuses_to_build_an_index_the_deployed_app_cannot_search(
    offline: Settings, capsys
) -> None:
    assert build_index.main(["--require-gemini"]) == 1
    assert "Gemini is not configured" in capsys.readouterr().out
    assert not (offline.data_dir / "index").exists()
