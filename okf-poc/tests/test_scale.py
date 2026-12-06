"""Issue #28: the conflict check is grouped by subject, and the structurer sees a filtered catalog."""
import random
import time
from datetime import date, timedelta
from itertools import combinations

from fakes import FakeLLM
from okf import Entry, validate_corpus
from okf_tools import bookkeeper as bk
from okf_tools.structurer import structure


def price(i, entity, start, value, **over):
    e = {"id": f"price-{entity}-{i}", "type": "pricing_scheme", "title": f"{entity} list price {i}",
         "entity": entity, "status": "approved", "approved_by": "m", "effective_from": start, "owner": "Commercial",
         "source": {"doc": "d.md"}, "facts": [{"key": "list_price_inr", "value": value}]}
    e.update(over)
    return Entry.model_validate(e)


def pairwise(entries):
    """The original all-pairs check, kept here as the reference."""
    active = [e for e in entries if e.status not in bk._INACTIVE]
    out = []
    for a, b in combinations(active, 2):
        if bk._subject(a) != bk._subject(b) or not bk._overlap(a, b):
            continue
        if bk._supersedes(a, b) or bk._supersedes(b, a):
            continue
        b_facts = {f.key: f.value for f in b.facts}
        out += [bk.Conflict((a.id, b.id), f.key, (f.value, b_facts[f.key]))
                for f in a.facts if f.key in b_facts and b_facts[f.key] != f.value]
    return out


def random_corpus(seed, n=300):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        start = date(2026, 1, 1) + timedelta(days=rng.randrange(0, 700))
        end = start + timedelta(days=rng.randrange(0, 200)) if rng.random() < 0.6 else None
        entity = f"dev-{rng.randrange(12)}"
        links = [{"kind": "supersedes", "target": f"price-{entity}-{(i + 1 + rng.randrange(n - 1)) % n}"}] if rng.random() < 0.3 else []
        status = rng.choice(["approved", "approved", "approved", "superseded", "draft"])
        out.append(price(i, entity, start, rng.choice([100, 200, 300]), effective_to=end, relations=links,
                         status=status, approved_by="m" if status == "approved" else None))
    return out


def test_grouped_check_finds_exactly_what_the_pairwise_check_did():
    for seed in range(5):
        es = random_corpus(seed)
        expected = pairwise(es)
        assert expected, "the random corpus should contain conflicts"
        assert bk.find_conflicts(es) == expected  # same conflicts, same order


def test_only_limits_the_check_to_the_given_entries():
    es = random_corpus(1)
    ids = {es[3].id, es[77].id}
    assert bk.find_conflicts(es, only=ids) == [c for c in pairwise(es) if ids & set(c.entries)]
    assert bk.find_conflicts(es, only=set()) == []


def big_corpus(n=3000):
    """n entries: 500 products with six consecutive, non-overlapping quarterly prices each."""
    out = []
    for i in range(n):
        q = i % 6
        start = date(2026 + q // 4, 1 + 3 * (q % 4), 1)
        out.append(price(i, f"dev-{i // 6}", start, 1000 + q, effective_to=start + timedelta(days=80)))
    return out


def test_3000_entries_are_checked_quickly():
    es = big_corpus()
    t = time.perf_counter()
    assert bk.find_conflicts(es) == [] and validate_corpus(es) == []
    assert time.perf_counter() - t < 1.0  # the pairwise check took seconds (4.5 million pairs)
    rival = price(9999, "dev-7", date(2026, 1, 1), 5, effective_to=date(2026, 2, 1))
    [c] = bk.find_conflicts(es + [rival])
    assert set(c.entries) == {"price-dev-7-42", "price-dev-7-9999"}


def test_small_kb_catalog_is_not_filtered():
    es = big_corpus(bk.CATALOG_LIMIT)
    assert bk.relevant_entries(es, "nothing in common") == es


def test_catalog_keeps_the_products_the_document_names():
    es = big_corpus()
    doc = "# Price list 2028\n\nDev 7 monitor: Rs 2,000.\nDEV-123: Rs 3,000.\n"
    got = bk.relevant_entries(es, doc)
    # "dev-1" and "dev-12" come along because they are prefixes of "dev-123": including too much is
    # fine, missing a product the document names is not
    assert {e.entity for e in got} == {"dev-7", "dev-12", "dev-123", "dev-1"}
    assert len(got) <= bk.CATALOG_LIMIT
    assert [e.id for e in got] == [e.id for e in es if e in got]  # corpus order


def test_catalog_is_capped_and_prefers_current_entries():
    es = [price(i, "dev-1", date(2020, 1, 1) + timedelta(days=i), 1, effective_to=None if i % 2 else date(2030, 1, 1),
                status="superseded" if i % 5 == 0 else "approved", approved_by=None if i % 5 == 0 else "m")
          for i in range(200)]
    got = bk.relevant_entries(es, "about dev-1", limit=10)
    assert len(got) == 10
    assert all(e.status.value == "approved" and e.effective_to is None for e in got)
    assert min(e.effective_from for e in got) > date(2020, 1, 1) + timedelta(days=170)  # the newest ones


def test_pdf_or_no_match_still_gives_a_bounded_catalog():
    es = big_corpus()
    assert len(bk.relevant_entries(es, None)) == bk.CATALOG_LIMIT
    assert len(bk.relevant_entries(es, "a brand new product")) == bk.CATALOG_LIMIT


def test_structurer_prompt_holds_the_filtered_catalog():
    es = big_corpus()
    draft = {"id": "price-dev-7-2028", "type": "pricing_scheme", "title": "dev-7 list price 2028",
             "entity": "dev-7", "effective_from": "2028-01-01", "owner": "Commercial",
             "facts": [{"key": "list_price_inr", "value": 2000}]}
    llm = FakeLLM([draft])
    structure(b"Dev-7 list price from 2028: Rs 2,000.", "p.md", llm, es)
    rows = [line for line in llm.prompts[0].splitlines() if line.startswith("- price-")]
    assert len(rows) == 6 and all("| dev-7 |" in r for r in rows)
    assert len(llm.prompts[0]) < 2000  # was one row per entry: about 200 kB for this corpus
