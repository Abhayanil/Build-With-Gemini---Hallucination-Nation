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


class FakeGitHub:
    """Stands in for okf_tools.github_pr._call. `files` is the base branch: repo path -> content."""

    def __init__(self, files: dict[str, bytes] | None = None, truncated: bool = False):
        self.files = dict(files or {})
        self.truncated = truncated
        self.calls: list[tuple[str, str]] = []
        self.bodies: dict[str, dict] = {}

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [c for c in self.calls if c[0] != "GET"]

    def __call__(self, method, path, body=None):
        import urllib.error

        from okf_tools.intake import blob_sha
        self.calls.append((method, path))
        if body is not None:
            self.bodies[path.rsplit("/", 1)[-1]] = body
        if method == "GET" and "/git/ref/heads/" in path:
            return {"object": {"sha": "head0"}}
        if method == "GET" and "/git/commits/" in path:
            return {"tree": {"sha": "tree0"}}
        if method == "GET" and "/git/trees/" in path:
            if self.truncated:
                return {"truncated": True, "tree": []}
            return {"truncated": False, "tree": [{"path": p, "type": "blob", "sha": blob_sha(c)}
                                                 for p, c in self.files.items()]}
        if method == "GET" and "/git/blobs/" in path:
            import base64
            sha = path.rsplit("/", 1)[1]
            [content] = [c for c in self.files.values() if blob_sha(c) == sha][:1]
            return {"content": base64.b64encode(content).decode(), "encoding": "base64"}
        if method == "GET" and "/contents/" in path:
            name = path.split("/contents/", 1)[1].split("?", 1)[0]
            if name not in self.files:
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
            return {"sha": blob_sha(self.files[name])}
        if path.endswith("/pulls"):
            return {"number": 7, "html_url": "https://github.com/o/r/pull/7"}
        return {"sha": "new"}
