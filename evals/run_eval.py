"""Evaluation runner (tester-owned). The builder may run it but must not edit scoring.

  python evals/run_eval.py --kb /tmp/okf-reference-kb               # uses okf_tools.search
  python evals/run_eval.py --kb /tmp/okf-reference-kb --oracle      # naive baseline
  python evals/run_eval.py --split heldout --kb <approved kb>       # tester only

Search contract (see openapi/search-api.yaml and docs/ARCHITECTURE.md):
  search(query, lang, as_of: date, kb_dir, limit=5) -> list[dict]
  each hit: entry_id, score (0..1), facts {key: value}, title, version, status, source
  Return [] (or only hits with score < ABSTAIN_BELOW) when nothing relevant exists.
Hard failure: serving an entry that okf.serving.eligible() rejects for the query's as_of.
"""
from __future__ import annotations

import argparse
import importlib
import json
import statistics
import sys
import time
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))
from okf import eligible, load_corpus  # noqa: E402

ABSTAIN_BELOW = 0.35


def _load_search(oracle: bool):
    if oracle:
        return importlib.import_module("oracle_search").search
    try:
        return importlib.import_module("okf_tools.search").search
    except ModuleNotFoundError as e:
        if e.name and e.name.startswith("okf_tools"):
            print("okf_tools.search is not implemented yet.")
            sys.exit(2)
        raise


def evaluate(search, kb_dir: str, queries: list[dict]) -> dict:
    by_id = {e.id: e for e in load_corpus(kb_dir)}
    rows, lat = [], []
    ineligible_served = 0
    for q in queries:
        as_of = date.fromisoformat(q["as_of"])
        t0 = time.perf_counter()
        hits = search(q["q"], q["lang"], as_of, kb_dir, 5)
        lat.append((time.perf_counter() - t0) * 1000)
        for h in hits:
            e = by_id.get(h["entry_id"])
            if e is None or not eligible(e, as_of):
                ineligible_served += 1
        exp = q["expect"]
        top = hits[0] if hits else None
        if exp.get("no_answer"):
            ok = top is None or top["score"] < ABSTAIN_BELOW
            why = "" if ok else f"answered with {top['entry_id']} (score {top['score']:.2f})"
        else:
            wanted = exp.get("entry_ids_any") or [exp["entry_id"]]
            ok = top is not None and top["entry_id"] in wanted
            why = "" if ok else f"top-1 was {top['entry_id'] if top else 'nothing'}, wanted {wanted}"
            if ok:
                for k, v in (exp.get("facts") or {}).items():
                    if top["facts"].get(k) != v:
                        ok, why = False, f"fact {k}={top['facts'].get(k)!r}, wanted {v!r}"
                        break
        rows.append({"id": q["id"], "ok": ok, "why": why, "tags": q.get("tags", [])})
    tags: dict[str, list[bool]] = {}
    for r in rows:
        for t in r["tags"]:
            tags.setdefault(t, []).append(r["ok"])
    lat_sorted = sorted(lat)
    return {
        "passed": sum(r["ok"] for r in rows), "total": len(rows),
        "ineligible_served": ineligible_served,
        "by_tag": {t: f"{sum(v)}/{len(v)}" for t, v in sorted(tags.items())},
        "latency_ms": {"p50": round(statistics.median(lat), 2),
                       "p95": round(lat_sorted[min(len(lat) - 1, int(0.95 * len(lat)))], 2)},
        "failures": [r for r in rows if not r["ok"]],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb", default="/tmp/okf-reference-kb")
    ap.add_argument("--split", choices=["dev", "heldout"], default="dev")
    ap.add_argument("--oracle", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    qpath = ROOT / "evals" / ("queries.yaml" if a.split == "dev" else "heldout/queries.yaml")
    queries = yaml.safe_load(qpath.read_text(encoding="utf-8"))["queries"]
    res = evaluate(_load_search(a.oracle), a.kb, queries)
    if a.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"{res['passed']}/{res['total']} passed | ineligible served: {res['ineligible_served']} | "
              f"latency p50 {res['latency_ms']['p50']} ms, p95 {res['latency_ms']['p95']} ms")
        print("by tag:", res["by_tag"])
        for f in res["failures"]:
            print(f"  FAIL {f['id']}: {f['why']}")
    sys.exit(1 if res["ineligible_served"] else 0)


if __name__ == "__main__":
    main()
