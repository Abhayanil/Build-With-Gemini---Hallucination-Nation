from pathlib import Path

import yaml

from build_reference_kb import reference_entries
from okf import Entry, dump_entry, load_entry, validate_corpus

ROOT = Path(__file__).resolve().parents[1]
GOLD = yaml.safe_load((ROOT / "evals/gold/dev.yaml").read_text(encoding="utf-8"))
QUERIES = yaml.safe_load((ROOT / "evals/queries.yaml").read_text(encoding="utf-8"))["queries"]


def test_gold_entries_are_valid_drafts():
    for raw in GOLD["entries"]:
        e = Entry.model_validate(raw)
        assert e.status.value == "draft" and e.approved_by is None


def test_gold_source_docs_exist():
    for raw in GOLD["entries"]:
        assert (ROOT / raw["source"]["doc"]).exists(), raw["id"]


def test_reference_corpus_is_clean():
    assert validate_corpus(reference_entries()) == []


def test_every_expected_entry_exists_and_facts_match():
    by_id = {e.id: e for e in reference_entries()}
    for q in QUERIES:
        exp = q["expect"]
        if exp.get("no_answer"):
            continue
        e = by_id[exp["entry_id"]]
        for k, v in (exp.get("facts") or {}).items():
            assert e.fact(k) == v, (q["id"], k)


def test_roundtrip(tmp_path):
    e = reference_entries()[0]
    p = tmp_path / "e.md"
    p.write_text(dump_entry(e), encoding="utf-8")
    assert load_entry(p) == e


def test_broken_relation_is_reported():
    es = reference_entries()
    es[0] = Entry.model_validate({**es[0].model_dump(mode="json"),
                                  "relations": [{"kind": "related", "target": "nope"}]})
    assert any("unknown id" in p for p in validate_corpus(es))


def test_heldout_never_in_repo_history_tree():
    # held-out files exist locally but are gitignored; the ignore rule must stay.
    assert "evals/heldout/" in (ROOT / ".gitignore").read_text()
