"""Persistent ChromaDB vector index over chunks of approved entries."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings as ChromaSettings

from voice_agent.clock import local_today
from voice_agent.contracts import EntryStatus, KnowledgeEntry, RetrievedChunk
from voice_agent.kb.chunking import chunk_entry
from voice_agent.kb.embedders import Embedder

COLLECTION = "knowledge"

# Effective windows are stored as yyyymmdd integers so the index can filter on them.
_ALWAYS = 0
_NO_END = 99991231


def _day(iso_date: str | None, default: int) -> int:
    return int(date.fromisoformat(iso_date).strftime("%Y%m%d")) if iso_date else default


def _iso_date(day: object) -> str | None:
    """A stored window bound back as an ISO date; None for "always", "no end" or not stored."""
    if not isinstance(day, int) or day in (_ALWAYS, _NO_END):
        return None
    return f"{day // 10000:04d}-{day // 100 % 100:02d}-{day % 100:02d}"


def _json_dict(stored: object) -> dict:
    """A dict stored as JSON text; empty for an index built before the field existed."""
    try:
        value = json.loads(stored) if isinstance(stored, str) else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class IndexMismatchError(RuntimeError):
    """The index is missing or was built by a different embedder than the one querying it."""


class VectorIndex:
    def __init__(self, index_dir: Path, embedder: Embedder) -> None:
        index_dir.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(
            path=str(index_dir), settings=ChromaSettings(anonymized_telemetry=False)
        )
        self._embedder = embedder

    def exists(self) -> bool:
        return any(c.name == COLLECTION for c in self._client.list_collections())

    def rebuild(self, entries: list[KnowledgeEntry]) -> int:
        """Drop the collection and index the APPROVED entries. Returns the chunk count."""
        chunks = [
            chunk
            for entry in entries
            if entry.status is EntryStatus.APPROVED
            for chunk in chunk_entry(entry)
        ]
        # Embed first so a failed embedding call leaves the old index in place.
        vectors = self._embedder.embed_documents([chunk.text for chunk in chunks])

        if self.exists():
            self._client.delete_collection(COLLECTION)
        collection = self._client.create_collection(
            COLLECTION,
            metadata={"hnsw:space": "cosine", "embedder": self._embedder.name, "windows": 1},
        )
        if chunks:
            collection.add(
                ids=[chunk.id for chunk in chunks],
                embeddings=vectors,
                documents=[chunk.text for chunk in chunks],
                metadatas=[
                    {
                        "entry_id": chunk.entry_id,
                        "title": chunk.title,
                        "version": chunk.version,
                        "category": chunk.category,
                        "path": chunk.path,
                        "source_type": chunk.source_type,
                        "source_ref": chunk.source_ref,
                        "eff_from": _day(chunk.effective_from, _ALWAYS),
                        "eff_to": _day(chunk.effective_to, _NO_END),
                        # Chroma metadata holds only scalars, so the typed facts go in as JSON.
                        "facts_json": json.dumps(chunk.facts, ensure_ascii=False),
                        "fact_units_json": json.dumps(chunk.fact_units, ensure_ascii=False),
                    }
                    for chunk in chunks
                ],
            )
        return len(chunks)

    def query(
        self,
        text: str,
        *,
        top_k: int,
        category: str | None = None,
        as_of: date | None = None,
    ) -> list[RetrievedChunk]:
        """Best passages from the entries in force on `as_of` (default: today in India)."""
        collection = self._open()
        size = collection.count()
        if size == 0 or top_k < 1 or not text.strip():
            return []
        filters: list[dict[str, object]] = [{"category": category}] if category else []
        # An index built before entries had effective windows has nothing to filter on.
        if (collection.metadata or {}).get("windows"):
            day = int((as_of or local_today()).strftime("%Y%m%d"))
            filters += [{"eff_from": {"$lte": day}}, {"eff_to": {"$gte": day}}]
        where = {"$and": filters} if len(filters) > 1 else (filters[0] if filters else None)
        result = collection.query(
            query_embeddings=[self._embedder.embed_query(text)],
            n_results=min(top_k, size),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        rows = zip(
            result["documents"][0], result["metadatas"][0], result["distances"][0], strict=True
        )
        return [
            RetrievedChunk(
                entry_id=str(meta["entry_id"]),
                title=str(meta["title"]),
                version=str(meta["version"]),
                category=str(meta["category"]),
                path=str(meta["path"]),
                source_type=str(meta.get("source_type") or "document"),
                source_ref=str(meta.get("source_ref") or ""),
                effective_from=_iso_date(meta.get("eff_from")),
                effective_to=_iso_date(meta.get("eff_to")),
                facts=_json_dict(meta.get("facts_json")),
                fact_units=_json_dict(meta.get("fact_units_json")),
                text=document,
                # Cosine distance is 1 - similarity; negative similarity counts as no match.
                score=min(1.0, max(0.0, 1.0 - distance)),
            )
            for document, meta, distance in rows
        ]

    def whole_entries(self, hits: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Widen passages to the full text of their entries, one result per entry.

        A section is indexed on its own, so a broad question ("what is the return
        window?") can match an entry's introduction while the section holding the fact
        ranks far lower. Entries are short, so the reader gets the whole entry instead.
        Order and score come from each entry's best passage.
        """
        best: dict[str, RetrievedChunk] = {}
        for hit in hits:
            best.setdefault(hit.entry_id, hit)
        if not best:
            return []
        stored = self._open().get(
            where={"entry_id": {"$in": list(best)}}, include=["documents", "metadatas"]
        )
        sections: dict[str, list[tuple[int, str]]] = {entry_id: [] for entry_id in best}
        rows = zip(stored["ids"], stored["documents"], stored["metadatas"], strict=True)
        for chunk_id, document, meta in rows:
            # Every chunk repeats the entry title as its first line; keep it only once.
            body = document.removeprefix(f"# {meta['title']}\n\n")
            number = int(chunk_id.rsplit("#", 1)[-1])
            sections[str(meta["entry_id"])].append((number, body))
        return [
            hit.model_copy(
                update={
                    "text": f"# {hit.title}\n\n"
                    + "\n\n".join(body for _, body in sorted(sections[entry_id]))
                }
            )
            for entry_id, hit in best.items()
        ]

    def _open(self) -> Collection:
        if not self.exists():
            raise IndexMismatchError(
                "The knowledge index has not been built. Run: uv run python scripts/build_index.py"
            )
        collection = self._client.get_collection(COLLECTION)
        built_with = (collection.metadata or {}).get("embedder")
        if built_with != self._embedder.name:
            raise IndexMismatchError(
                f"The knowledge index was built with embedder '{built_with}' but queries use "
                f"'{self._embedder.name}'. Rebuild it: uv run python scripts/build_index.py"
            )
        return collection
