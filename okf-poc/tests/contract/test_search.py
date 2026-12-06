"""Contract for okf_tools.search. Skipped until the builder implements the module.

Bars (dev split, reference KB). Raise them as the system matures; never lower them.
"""
import pytest

pytest.importorskip("okf_tools.search")

from build_reference_kb import main as build_kb  # noqa: E402
from run_eval import evaluate  # noqa: E402

import yaml  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
QUERIES = yaml.safe_load((ROOT / "evals/queries.yaml").read_text(encoding="utf-8"))["queries"]


@pytest.fixture(scope="module")
def kb(tmp_path_factory):
    d = tmp_path_factory.mktemp("kb")
    build_kb(str(d))
    return str(d)


def test_never_serves_ineligible_entries(kb):
    from okf_tools.search import search
    assert evaluate(search, kb, QUERIES)["ineligible_served"] == 0


def test_dev_bar(kb):
    from okf_tools.search import search
    res = evaluate(search, kb, QUERIES)
    assert res["passed"] / res["total"] >= 0.85, res["failures"]


def test_exact_identifiers_and_as_of_are_perfect(kb):
    from okf_tools.search import search
    res = evaluate(search, kb, [q for q in QUERIES if {"as_of", "troubleshooting"} & set(q["tags"])])
    assert res["passed"] == res["total"], res["failures"]
