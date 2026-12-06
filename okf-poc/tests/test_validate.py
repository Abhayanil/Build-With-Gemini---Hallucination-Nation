import pytest

from build_reference_kb import reference_entries
from okf import dump_entry
from okf_tools.validate import check, check_all, main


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
    assert "broken.md" in text and "duplicate id: warranty-vireo-ecg-3-v2" in text
    assert "warranty-x says it replaces nope, but there is no entry with that id" in text


def test_schema_errors_are_in_plain_words(tmp_path):
    (tmp_path / "broken.md").write_text(
        "---\nid: Bad Id\ntype: guarantee\ntitle: Warranty\nentity: vireo-x\neffective_from: next week\n"
        "source: {doc: d.md}\nprice_guess: 1\nfacts:\n  - {key: Warranty Months, value: [1]}\n---\n")
    _, [line] = check(tmp_path)
    for part in ["id: must be lowercase letters, digits and hyphens, like vireo-ecg-3 (got 'Bad Id')",
                 "type: must be one of: product_spec, pricing_scheme, troubleshooting or warranty (got 'guarantee')",
                 "effective_from: must be a date written as YYYY-MM-DD (got 'next week')",
                 "owner: is missing; add it",
                 "price_guess: is not a field this format knows",
                 "facts #1 key: must be lowercase letters, digits and underscores, like warranty_months",
                 "facts #1 value: must be a number, true/false or text"]:
        assert part in line, (part, line)
    assert "String should match" not in line and "Input should be" not in line
    assert line.count("facts #1 value") == 1  # one line, not one per allowed type


def test_conflict_is_reported_in_plain_words(tmp_path):
    es = reference_entries()
    v2 = next(e for e in es if e.id == "warranty-vireo-ecg-3-v2")
    rival = v2.model_copy(update={"id": "warranty-vireo-ecg-3-faq", "relations": [],
                                  "facts": [v2.facts[0].model_copy(update={"value": 36})]})
    write(tmp_path, es + [rival])
    _, problems = check(tmp_path)
    assert any("warranty-vireo-ecg-3-faq and warranty-vireo-ecg-3-v2 disagree on warranty_months (36 vs 12)" in p
               for p in problems)


def test_unknown_applies_to_warns_and_does_not_fail(tmp_path, capsys, monkeypatch):
    es = reference_entries()
    scheme = next(e for e in es if e.id == "scheme-clinic-starter-2026")
    write(tmp_path, [scheme])  # the specs it applies to are not there
    n, problems, warnings = check_all(tmp_path)
    assert n == 1 and problems == [] and len(warnings) == len(scheme.relations) > 0
    monkeypatch.setattr("sys.argv", ["validate", str(tmp_path)])
    with pytest.raises(SystemExit) as e:
        main()
    assert e.value.code == 0 and "warning: " in capsys.readouterr().err


def test_the_seeded_kb_passes(tmp_path):
    from pathlib import Path
    n, problems, warnings = check_all(Path(__file__).resolve().parents[1] / "kb")
    assert n == 16 and problems == [] and warnings == []


def test_empty_kb_is_clean(tmp_path):
    assert check(tmp_path) == (0, [])
