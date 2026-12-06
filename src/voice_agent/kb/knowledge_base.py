"""LocalKnowledgeBase: the file-and-Chroma implementation of contracts.KnowledgeBase."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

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
        as_of: date | None = None,
    ) -> list[RetrievedChunk]:
        """Search the entries in force on `as_of` (default: today)."""
        hits = self.index.query(query, top_k=top_k, category=category, as_of=as_of)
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


class FirestoreRecordsKnowledgeBase(LocalKnowledgeBase):
    """The local knowledge base, with what it writes at runtime kept in Firestore.

    Entries and the index are read-only while serving, so they stay as files. Unanswered
    questions and captured tips are new records, and on a host whose disk is wiped on
    restart they would be lost, so they go to the `gaps` and `tips` collections instead.
    """

    def __init__(
        self, knowledge_dir: Path, data_dir: Path, embedder: Embedder, client: Any
    ) -> None:
        super().__init__(knowledge_dir, data_dir, embedder)
        self._db = client

    def log_gap(self, question: str, *, language: str, session_id: str | None = None) -> ContentGap:
        gap = ContentGap(
            id=f"gap-{uuid.uuid4().hex[:12]}",
            question=question,
            language=language,
            session_id=session_id,
            created_at=datetime.now(UTC),
        )
        self._db.collection("gaps").document(gap.id).set(gap.model_dump(exclude={"id"}))
        return gap

    def capture_tip(self, text: str, *, language: str, session_id: str | None = None) -> TipDraft:
        now = datetime.now(UTC)
        tip = TipDraft(
            id=f"tip-{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}",
            text=text,
            language=language,
            session_id=session_id,
            path="",
            created_at=now,
        )
        tip.path = f"firestore:tips/{tip.id}"
        self._db.collection("tips").document(tip.id).set(
            {**tip.model_dump(exclude={"id", "path"}), "status": EntryStatus.DRAFT.value}
        )
        return tip


def build_knowledge_base(settings: Settings) -> LocalKnowledgeBase:
    """Knowledge base for these settings; builds the index if there is none yet.

    Uses Gemini embeddings when `settings.genai_configured`, else the offline embedder."""
    embedder = make_embedder(settings)
    kb: LocalKnowledgeBase
    if settings.storage_backend == "firestore":
        from voice_agent.firestore_client import make_firestore_client

        kb = FirestoreRecordsKnowledgeBase(
            settings.knowledge_dir, settings.data_dir, embedder, make_firestore_client(settings)
        )
    else:
        kb = LocalKnowledgeBase(settings.knowledge_dir, settings.data_dir, embedder)
    if not kb.index.exists():
        kb.rebuild_index()
    return kb
