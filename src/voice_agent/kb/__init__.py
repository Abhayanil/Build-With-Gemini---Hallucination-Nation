"""Knowledge base: entry loading, validation, chunking, embeddings, index, gaps, tips."""

from voice_agent.kb.chunking import Chunk, chunk_entry
from voice_agent.kb.embedders import (
    DEFAULT_EMBEDDING_MODEL,
    VERTEX_EMBEDDING_MODEL,
    Embedder,
    GeminiEmbedder,
    HashingEmbedder,
    make_embedder,
)
from voice_agent.kb.entries import EntryError, load_entries, parse_entry
from voice_agent.kb.index import IndexMismatchError, VectorIndex
from voice_agent.kb.knowledge_base import LocalKnowledgeBase, build_knowledge_base

__all__ = [
    "DEFAULT_EMBEDDING_MODEL",
    "VERTEX_EMBEDDING_MODEL",
    "Chunk",
    "Embedder",
    "EntryError",
    "GeminiEmbedder",
    "HashingEmbedder",
    "IndexMismatchError",
    "LocalKnowledgeBase",
    "VectorIndex",
    "build_knowledge_base",
    "chunk_entry",
    "load_entries",
    "make_embedder",
    "parse_entry",
]
