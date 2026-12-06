import pytest

from okf_tools.structurer import EntriesInvalid, NoModel, read_entries_file, structure

TWO = b"""---
id: price-cardiora-pulse-3-2027-q1
type: pricing_scheme
title: Cardiora Pulse-3 list price 2027 Q1
entity: cardiora-pulse-3
status: approved
approved_by: someone
effective_from: 2027-01-01
owner: Commercial Operations
facts:
  - {key: list_price_inr, value: 42000}
---
Pulse-3 list price from 1 Jan 2027.

---
id: price-cardiora-hub-2027-q1
type: pricing_scheme
title: Cardiora Hub list price 2027 Q1
entity: cardiora-hub
effective_from: 2027-01-01
owner: Commercial Operations
source: {doc: original.pdf, section: Table 1}
facts:
  - {key: list_price_inr, value: 24000}
---
"""


def test_reads_multiple_entries_with_bodies():
    items = read_entries_file(TWO.decode())
    assert [i["id"] for i in items] == ["price-cardiora-pulse-3-2027-q1", "price-cardiora-hub-2027-q1"]
    assert items[0]["body"].startswith("Pulse-3 list price") and items[1]["body"] == ""


@pytest.mark.parametrize("text", [
    "# Price list\nValid from 2027-01-01\n",                 # a normal document
    "Intro text\n---\nid: x\ntype: warranty\n---\n",       # prose before the frontmatter
    "---\ntitle: notes\n---\nhello\n",                     # frontmatter that is not an entry
])
def test_normal_documents_are_not_entries(text):
    assert read_entries_file(text) is None


def test_entries_file_needs_no_model_and_keeps_safety_rules():
    res = structure(TWO, "inbox/submitted/prices.md", llm=None)
    assert res.mode == "entries"
    assert [e.id for e in res.entries] == ["price-cardiora-hub-2027-q1"]  # the self-approved one is dropped
    hub = res.entries[0]
    assert hub.status.value == "draft" and hub.approved_by is None
    assert hub.source.doc == "inbox/submitted/prices.md" and hub.source.section == "Table 1"
    text = "\n".join(res.warnings)
    assert "uploaded file tried to set status='approved'" in text and "Gemini was not used" in text


def test_invalid_entries_fail_without_retry():
    bad = b"---\nid: warranty-x\ntype: warranty\ntitle: Warranty\nentity: e\neffective_from: 2026-01-01\nowner: o\n---\n"
    with pytest.raises(EntriesInvalid, match="missing required facts: \\['warranty_months'\\]"):
        structure(bad, "w.md", llm=None)


def test_raw_document_without_model_raises_no_model():
    with pytest.raises(NoModel):
        structure(b"# Price list\nPulse-3: 42,000\n", "p.md", llm=None)


def test_impossible_date_is_a_readable_error():
    with pytest.raises(EntriesInvalid, match="entry 1: cannot read the YAML .*month must be in 1..12"):
        read_entries_file("---\nid: x\ntype: warranty\neffective_from: 2026-13-01\n---\n")
