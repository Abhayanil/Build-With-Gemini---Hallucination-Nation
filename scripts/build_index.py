"""Validate the knowledge entries, then rebuild the vector index from the approved ones.

Usage: uv run python scripts/build_index.py [--require-gemini]

--require-gemini: fail instead of falling back to the offline embedder. A deployed app
embeds questions with Gemini and cannot search an index built any other way, so the deploy
script and the reindex workflow pass this.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Runnable without an installed package: put src/ on the path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voice_agent.config import get_settings
from voice_agent.kb import LocalKnowledgeBase, load_entries, make_embedder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--require-gemini", action="store_true")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.require_gemini and not settings.genai_configured:
        print(
            "ERROR Gemini is not configured (set GOOGLE_GENAI_USE_VERTEXAI=true and "
            "GOOGLE_CLOUD_PROJECT); index not rebuilt"
        )
        return 1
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
