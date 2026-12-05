"""Validate every knowledge entry. Exits 1 and prints the errors if any entry is invalid.

Usage: uv run python scripts/validate_kb.py [knowledge_dir]
"""

from __future__ import annotations

import sys
from pathlib import Path

# Runnable without an installed package: put src/ on the path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from collections import Counter

from voice_agent.config import get_settings
from voice_agent.kb import load_entries


def main(argv: list[str]) -> int:
    knowledge_dir = Path(argv[1]) if len(argv) > 1 else get_settings().knowledge_dir
    entries, errors = load_entries(knowledge_dir)

    for error in errors:
        print(f"ERROR {error}")
    if errors:
        print(f"{len(errors)} error(s) in {knowledge_dir / 'entries'}")
        return 1
    if not entries:
        print(f"ERROR no entries found under {knowledge_dir / 'entries'}")
        return 1

    by_status = Counter(entry.status.value for entry in entries)
    summary = ", ".join(f"{count} {status}" for status, count in sorted(by_status.items()))
    print(f"OK {len(entries)} entries valid ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
