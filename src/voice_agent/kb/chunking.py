"""Split an entry body into retrieval chunks on `##` headings."""

from __future__ import annotations

from dataclasses import dataclass, field

from voice_agent.contracts import FactValue, KnowledgeEntry


@dataclass(frozen=True)
class Chunk:
    id: str
    entry_id: str
    title: str
    version: str
    category: str
    path: str
    text: str
    source_type: str = "document"
    source_ref: str = ""
    effective_from: str | None = None
    effective_to: str | None = None
    # The entry's exact values, repeated on each of its chunks.
    facts: dict[str, FactValue] = field(default_factory=dict)
    fact_units: dict[str, str] = field(default_factory=dict)


def chunk_entry(entry: KnowledgeEntry) -> list[Chunk]:
    """One chunk per `##` section, plus one for any text before the first heading.

    Every chunk starts with the entry title so a section read on its own still
    says what it is about.
    """
    sections: list[list[str]] = [[]]
    for line in entry.body.splitlines():
        if line.startswith("## "):
            sections.append([])
        sections[-1].append(line)

    texts = [text for text in ("\n".join(lines).strip() for lines in sections) if text]
    return [
        Chunk(
            id=f"{entry.id}#{number}",
            entry_id=entry.id,
            title=entry.title,
            version=entry.version,
            category=entry.category,
            path=entry.path,
            text=f"# {entry.title}\n\n{text}",
            source_type=entry.source_type.value,
            source_ref=entry.source_ref or "",
            effective_from=entry.effective_from,
            effective_to=entry.effective_to,
            facts=dict(entry.facts),
            fact_units=dict(entry.fact_units),
        )
        for number, text in enumerate(texts)
    ]
