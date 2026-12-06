"""Fake LLM for tests: answers with the gold entries for the document it is given."""
import copy
import json
from pathlib import Path

import yaml

GOLD = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals" / "gold" / "dev.yaml").read_text())


def gold_for(doc_basename: str) -> list[dict]:
    out = []
    for e in GOLD["entries"]:
        if Path(e["source"]["doc"]).name == doc_basename:
            e = {k: copy.deepcopy(v) for k, v in e.items() if k not in ("status", "version", "source")}
            out.append(e)
    return out


class FakeLLM:
    """Returns the queued responses in order (str or list of entry dicts)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    def __call__(self, system, prompt, document, mime):
        self.prompts.append(prompt)
        r = self.responses.pop(0)
        return r if isinstance(r, str) else json.dumps({"entries": r})
