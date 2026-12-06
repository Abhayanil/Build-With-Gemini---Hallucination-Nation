"""Upload page + API: a teammate submits a document, reviews the drafts, then opens a PR.

  uvicorn okf_tools.server:app --port 8100        (from okf-poc/, after pip install -e ".[server]")

Env (or okf-poc/.env): Gemini (see okf_tools/llm.py), GitHub (see okf_tools/github_pr.py),
OKF_KB_DIR (default okf-poc/kb). The kb is read from local disk: `git pull` before a session
so replacements and conflicts are checked against what is merged.
"""
from __future__ import annotations

import os
import uuid
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from okf_tools import github_pr, llm
from okf_tools.intake import Intake, pr_body, run_intake
from okf_tools.structurer import MIME, EntriesInvalid, LLMError, NoModel, StructurerError

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 5 * 1024 * 1024


def _load_dotenv(path: Path) -> None:
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                v = v.strip()
                if v[:1] in ("\"", "'") and v.find(v[0], 1) > 0:  # quoted: keep the inside, drop a comment
                    v = v[1:v.find(v[0], 1)]
                else:
                    v = v.split(" #", 1)[0].strip()
                os.environ.setdefault(k.strip().removeprefix("export ").strip(), v)


_load_dotenv(ROOT / ".env")
app = FastAPI(title="OKF intake")
app.state.llm = None  # tests inject a fake; otherwise Gemini on first use
_pending: OrderedDict[str, tuple[Intake, str]] = OrderedDict()  # intake id -> (intake, requester)


def _kb_dir() -> Path:
    return Path(os.getenv("OKF_KB_DIR", ROOT / "kb"))


def _entry_json(e) -> dict:
    return {"id": e.id, "type": e.type.value, "title": e.title, "entity": e.entity,
            "effective_from": str(e.effective_from),
            "effective_to": str(e.effective_to) if e.effective_to else None,
            "status": e.status.value, "owner": e.owner,
            "relations": [{"kind": r.kind.value, "target": r.target} for r in e.relations],
            "facts": [{"key": f.key, "value": f.value, "unit": f.unit, "provenance": f.provenance.value}
                      for f in e.facts]}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "web" / "index.html")


@app.get("/api/health")
def health() -> dict:
    return {"gemini": app.state.llm is not None or llm.configured(), "github": github_pr.configured(),
            "kb_entries": len(list(_kb_dir().rglob("*.md"))) if _kb_dir().exists() else 0}


@app.post("/api/intake")
async def intake(file: UploadFile = File(...), requester: str = Form("")) -> dict:
    name = file.filename or "document.txt"
    if Path(name).suffix.lower() not in MIME:
        raise HTTPException(415, f"Use one of: {', '.join(MIME)}")
    data = await file.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "File is empty or larger than 5 MB")
    if app.state.llm is None and llm.configured():
        app.state.llm = llm.gemini()
    try:  # the Gemini call blocks; keep the event loop free for other users
        it = await run_in_threadpool(run_intake, data, name, _kb_dir(), app.state.llm)
    except EntriesInvalid as e:
        raise HTTPException(400, "The entries in this file have errors: " + "; ".join(str(e).splitlines()[:8]))
    except NoModel:
        raise HTTPException(503, "This document needs Gemini, which is not set up on the server. Upload a file of "
                                 "ready-made OKF entries instead, or ask the maintainer to add a Gemini key.")
    except LLMError:
        raise HTTPException(502, "Gemini is busy or unreachable. Try again in a minute.")
    except StructurerError as e:
        raise HTTPException(422, f"Could not turn the document into valid entries. {e}")
    iid = uuid.uuid4().hex
    _pending[iid] = (it, requester.strip()[:100])
    while len(_pending) > 50:
        _pending.popitem(last=False)
    return {"id": iid, "doc": it.doc, "mode": it.mode,
            "drafts": [{**_entry_json(e), "flagged": it.flagged.get(e.id, [])} for e in it.drafts],
            "updates": [{"id": new.id, "before": _entry_json(old), "after": _entry_json(new)}
                        for old, new in it.updates],
            "conflicts": [{"entries": list(c.entries), "key": c.key, "values": list(c.values)}
                          for c in it.conflicts],
            "problems": it.problems, "warnings": it.warnings,
            "files": sorted(it.files), "pr_body": pr_body(it, requester.strip()[:100] or None),
            "can_submit": not it.blocked and github_pr.configured()}


@app.post("/api/intake/{iid}/pr")
def submit(iid: str) -> dict:
    if iid not in _pending:
        raise HTTPException(404, "Unknown or expired submission. Upload the document again.")
    it, requester = _pending[iid]
    if it.blocked:
        raise HTTPException(409, "Fix the validation problems first")
    if not github_pr.configured():
        raise HTTPException(503, "GitHub is not configured on the server (GITHUB_TOKEN, GITHUB_REPO)")
    try:
        url = github_pr.open_pr(it, pr_body(it, requester or None))
    except Exception as e:  # surface a short reason, not a stack trace
        raise HTTPException(502, f"GitHub rejected the change: {type(e).__name__}") from e
    del _pending[iid]
    return {"url": url}
