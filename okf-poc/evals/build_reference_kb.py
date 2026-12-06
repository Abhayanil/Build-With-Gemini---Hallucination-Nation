"""Turn the dev answer key into an APPROVED reference kb (approved_by=gold-fixture).

Used to develop and test search/indexing before the structurer pipeline works.
Usage: python evals/build_reference_kb.py [out_dir]   (default: /tmp/okf-reference-kb)
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from okf import Entry, dump_entry  # noqa: E402

GOLD = Path(__file__).parent / "gold" / "dev.yaml"


def reference_entries(gold_path: Path = GOLD) -> list[Entry]:
    gold = yaml.safe_load(gold_path.read_text(encoding="utf-8"))
    patches = {b["id"]: b["set"] for b in gold.get("bookkeeper_expected", [])}
    out: list[Entry] = []
    for raw in gold["entries"]:
        raw = dict(raw)
        raw.update(patches.get(raw["id"], {}))
        if raw.get("status") != "superseded":
            raw["status"] = "approved"
            raw["approved_by"] = "gold-fixture"
        lines = [f"# {raw['title']}", ""]
        lines += [f"- {f['key']}: {f['value']}" + (f" {f['unit']}" if f.get("unit") else "")
                  for f in raw["facts"]]
        raw["body"] = "\n".join(lines) + "\n"
        out.append(Entry.model_validate(raw))
    return out


def main(out_dir: str = "/tmp/okf-reference-kb") -> None:
    out = Path(out_dir)
    for e in reference_entries():
        p = out / e.type.value / f"{e.id}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(dump_entry(e), encoding="utf-8")
    print(f"wrote {len(list(out.rglob('*.md')))} entries to {out}")


if __name__ == "__main__":
    main(*sys.argv[1:2])
