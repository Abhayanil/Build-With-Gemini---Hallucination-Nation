from build_reference_kb import reference_entries
from okf import dump_entry
from okf_tools.validate import check


def write(d, entries):
    for e in entries:
        (d / f"{e.id}.md").write_text(dump_entry(e))


def test_reference_kb_is_clean(tmp_path):
    write(tmp_path, reference_entries())
    n, problems = check(tmp_path)
    assert n == 16 and problems == []


def test_reports_schema_relation_duplicate_and_conflict(tmp_path):
    es = reference_entries()
    v2 = next(e for e in es if e.id == "warranty-vireo-ecg-3-v2")
    write(tmp_path, es)
    (tmp_path / "dup.md").write_text(dump_entry(v2))  # duplicate id
    bad_rel = v2.model_copy(update={"id": "warranty-x", "relations": [v2.relations[0].model_copy(update={"target": "nope"})]})
    (tmp_path / "rel.md").write_text(dump_entry(bad_rel))  # unknown target, and a conflict-free twin of v2
    (tmp_path / "broken.md").write_text("---\nid: Bad Id\n---\n")
    n, problems = check(tmp_path)
    text = "\n".join(problems)
    assert "broken.md" in text and "duplicate id: warranty-vireo-ecg-3-v2" in text and "unknown id nope" in text


def test_empty_kb_is_clean(tmp_path):
    assert check(tmp_path) == (0, [])
