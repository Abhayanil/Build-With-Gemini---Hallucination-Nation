"""Validate the knowledge entries, then rebuild the vector index from the approved ones.

Usage: uv run python scripts/build_index.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Runnable without an installed package: put src/ on the path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voice_agent.config import get_settings
from voice_agent.kb import LocalKnowledgeBase, load_entries, make_embedder


def main() -> int:
    settings = get_settings()
    entries, errors = load_entries(settings.knowledge_dir)
    for error in errors:
        print(f"ERROR {error}")
    if errors:
        print(f"{len(errors)} error(s); index not rebuilt")
        return 1

    embedder = make_embedder(settings)
    if not settings.genai_configured:
        print("Gemini is not configured: using the offline hashing embedder (lexical match only)")

    kb = LocalKnowledgeBase(settings.knowledge_dir, settings.data_dir, embedder)
    indexed, chunks = kb.rebuild_index()
    print(
        f"Indexed {indexed} approved entries ({len(entries) - indexed} draft/retired skipped) "
        f"as {chunks} chunks with {embedder.name} into {settings.data_dir / 'index'}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
