from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from voice_agent.kb import HashingEmbedder, LocalKnowledgeBase

REPO_KNOWLEDGE = Path(__file__).resolve().parents[2] / "knowledge"
# The PulseKit and Vireo knowledge the agent served before it moved to Cardiora Health
# (2026-12-06), kept as a fixed sample: it covers every source type (document, ticket,
# wiki, chat), drafts and retired entries, which the search tests rely on.
SAMPLE_KNOWLEDGE = Path(__file__).resolve().parents[1] / "fixtures" / "knowledge"

WriteEntry = Callable[..., Path]


@pytest.fixture
def knowledge_dir(tmp_path: Path) -> Path:
    path = tmp_path / "knowledge"
    (path / "entries").mkdir(parents=True)
    return path


@pytest.fixture
def write_entry(knowledge_dir: Path) -> WriteEntry:
    """Write an entry file; keyword arguments override or (with None) drop front-matter keys."""

    def _write(
        entry_id: str = "sample",
        *,
        body: str = "Intro.\n\n## Section\n\nText.",
        filename: str | None = None,
        **overrides: object,
    ) -> Path:
        meta: dict[str, object] = {
            "id": entry_id,
            "title": f"Title of {entry_id}",
            "version": "1.0.0",
            "status": "approved",
            "language": "en",
            "category": "product",
            "tags": "[a, b]",
            "owner": "team",
            "approved_by": "a.reviewer",
            "updated": "2026-11-20",
        }
        meta.update(overrides)
        front = "\n".join(f"{key}: {value}" for key, value in meta.items() if value is not None)
        folder = knowledge_dir / "entries" / str(meta["category"])
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / (filename or f"{entry_id}.md")
        file.write_text(f"---\n{front}\n---\n\n{body}\n", encoding="utf-8")
        return file

    return _write


@pytest.fixture(scope="module")
def sample_kb(tmp_path_factory: pytest.TempPathFactory) -> LocalKnowledgeBase:
    """The fixed sample entries, indexed offline into a temporary data directory."""
    kb = LocalKnowledgeBase(SAMPLE_KNOWLEDGE, tmp_path_factory.mktemp("data"), HashingEmbedder())
    kb.rebuild_index()
    return kb


@pytest.fixture(scope="module")
def repo_kb(tmp_path_factory: pytest.TempPathFactory) -> LocalKnowledgeBase:
    """The knowledge the agent serves (knowledge/), indexed offline."""
    kb = LocalKnowledgeBase(REPO_KNOWLEDGE, tmp_path_factory.mktemp("data"), HashingEmbedder())
    kb.rebuild_index()
    return kb
