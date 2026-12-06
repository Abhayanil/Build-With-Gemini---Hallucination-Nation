"""LocalKnowledgeBase: the file-and-Chroma implementation of contracts.KnowledgeBase."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

from voice_agent.config import Settings
from voice_agent.contracts import ContentGap, EntryStatus, RetrievedChunk, TipDraft
from voice_agent.kb.embedders import Embedder, make_embedder
from voice_agent.kb.entries import load_entries, render_entry
from voice_agent.kb.index import VectorIndex


class LocalKnowledgeBase:
    def __init__(self, knowledge_dir: Path, data_dir: Path, embedder: Embedder) -> None:
        self.knowledge_dir = knowledge_dir
        self.data_dir = data_dir
        self.index = VectorIndex(data_dir / "index", embedder)

    def rebuild_index(self) -> tuple[int, int]:
        """Reindex from the entry files. Returns (approved entries indexed, chunks).

        Invalid entries are skipped; `scripts/validate_kb.py` reports them.
        """
        entries, _errors = load_entries(self.knowledge_dir)
        indexed = [entry for entry in entries if entry.status is EntryStatus.APPROVED]
        return len(indexed), self.index.rebuild(indexed)

    def search(
        self,
        query: str,
        *,
        top_k: int = 4,
        category: str | None = None,
        whole_entries: bool = False,
    ) -> list[RetrievedChunk]:
        hits = self.index.query(query, top_k=top_k, category=category)
        return self.index.whole_entries(hits) if whole_entries else hits

    def log_gap(self, question: str, *, language: str, session_id: str | None = None) -> ContentGap:
        gap = ContentGap(
            id=f"gap-{uuid.uuid4().hex[:12]}",
            question=question,
            language=language,
            session_id=session_id,
            created_at=datetime.now(UTC),
        )
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with (self.data_dir / "gaps.jsonl").open("a", encoding="utf-8") as file:
            file.write(gap.model_dump_json() + "\n")
        return gap

    def capture_tip(self, text: str, *, language: str, session_id: str | None = None) -> TipDraft:
        now = datetime.now(UTC)
        tip_id = f"tip-{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        drafts_dir = self.knowledge_dir / "drafts"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        file = drafts_dir / f"{tip_id}.md"

        first_line = " ".join(text.split())
        meta: dict[str, object] = {
            "id": tip_id,
            "title": first_line[:77] + "..." if len(first_line) > 80 else first_line,
            "version": "0.1.0",
            "status": EntryStatus.DRAFT.value,
            "language": language,
            "category": "tip",
            "tags": ["captured-tip"],
            "owner": "unassigned",
            "updated": now.date().isoformat(),
        }
        if session_id:
            meta["session_id"] = session_id
        file.write_text(render_entry(meta, text), encoding="utf-8")

        try:
            path = file.relative_to(self.knowledge_dir.parent).as_posix()
        except ValueError:
            path = file.as_posix()
        return TipDraft(
            id=tip_id,
            text=text,
            language=language,
            session_id=session_id,
            path=path,
            created_at=now,
        )


def build_knowledge_base(settings: Settings) -> LocalKnowledgeBase:
    """Knowledge base for these settings; builds the index if there is none yet.

    Uses Gemini embeddings when `settings.genai_configured`, else the offline embedder."""
    kb = LocalKnowledgeBase(settings.knowledge_dir, settings.data_dir, make_embedder(settings))
    if not kb.index.exists():
        kb.rebuild_index()
    return kb
