"""Upload page + API: a teammate submits a document, reviews the drafts, then opens a PR.

  uvicorn okf_tools.server:app --port 8100        (from okf-poc/, after pip install -e ".[server]")

Env (or okf-poc/.env): Gemini (see okf_tools/llm.py), GitHub (see okf_tools/github_pr.py),
OKF_KB_DIR (default okf-poc/kb). The kb is read from local disk: `git pull` before a session
so replacements and conflicts are checked against what is merged.

Also here: the read API for the voice agent (okf_tools/api.py: /search, /entry, /gaps,
/health). Where intakes are kept is OKF_STORAGE (okf_tools/storage.py); who the requester
is comes from OKF_AUTH (okf_tools/identity.py). Hosting it: docs/DEPLOY.md.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from okf_tools import api, bulk, github_pr, identity, llm
from okf_tools.intake import Intake, pr_body, run_intake
from okf_tools.structurer import MIME, EntriesInvalid, LLMError, NoKnowledge, NoModel, StructurerError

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
app.include_router(api.router)  # /search, /entry/{id}, /gaps, /health


@app.middleware("http")
async def _identify(request: Request, call_next):
    """With OKF_AUTH=iap every request must carry a valid IAP assertion (identity.py)."""
    try:
        request.state.identity = identity.identify(request.headers)
    except identity.AuthError as e:
        return JSONResponse({"detail": f"Sign-in required: {e}."}, status_code=401)
    except identity.AuthUnavailable as e:
        return JSONResponse({"detail": f"Sign-in cannot be checked on this server: {e}."}, status_code=503)
    return await call_next(request)


def _requester(request: Request, typed: str) -> str:
    """The signed-in email when there is one; otherwise the name the person typed."""
    who = request.state.identity
    return who.email if who else typed.strip()[:100]


def _kb_dir() -> Path:
    return Path(os.getenv("OKF_KB_DIR", ROOT / "kb"))


def _entry_json(e) -> dict:
    return {"id": e.id, "type": e.type.value, "title": e.title, "entity": e.entity,
            "effective_from": str(e.effective_from),
            "effective_to": str(e.effective_to) if e.effective_to else None,
            "status": e.status.value, "owner": e.owner, "source": e.source.doc.rsplit("/", 1)[-1],
            "review_by": str(e.review_by) if e.review_by else None,
            "relations": [{"kind": r.kind.value, "target": r.target} for r in e.relations],
            "facts": [{"key": f.key, "value": f.value, "unit": f.unit, "provenance": f.provenance.value}
                      for f in e.facts]}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "web" / "index.html")


@app.get("/api/health")
def health(request: Request) -> dict:
    who = request.state.identity
    return {"gemini": app.state.llm is not None or llm.configured(), "github": github_pr.configured(),
            "kb_entries": len(list(_kb_dir().rglob("*.md"))) if _kb_dir().exists() else 0,
            "user": who.email if who else None, "storage": api.store().backend}


async def _read_upload(file: UploadFile) -> tuple[str, bytes]:
    name = file.filename or "document.txt"
    if Path(name).suffix.lower() not in MIME:
        raise HTTPException(415, f"Use one of: {', '.join(MIME)}")
    data = await file.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "File is empty or larger than 5 MB")
    return name, data


def _model():
    if app.state.llm is None and llm.configured():
        app.state.llm = llm.gemini()
    return app.state.llm


def _http_error(e: Exception, doc: str = "") -> HTTPException:
    """A plain message for the page, naming the document when several were uploaded."""
    where = f"{doc}: " if doc else ""
    if isinstance(e, EntriesInvalid):
        return HTTPException(400, f"{where}The entries in this file have errors: " + "; ".join(str(e).splitlines()[:8]))
    if isinstance(e, NoModel):
        return HTTPException(503, f"{where}This document needs Gemini, which is not set up on the server. Upload a "
                                  "file of ready-made OKF entries instead, or ask the maintainer to add a Gemini key.")
    if isinstance(e, NoKnowledge):
        return HTTPException(422, f"{where}This document has no product information to add: no product specs, "
                                  "prices, schemes, warranties or fault codes were found. Nothing was saved.")
    if isinstance(e, LLMError):
        return HTTPException(502, f"{where}Gemini is busy or unreachable. Try again in a minute.")
    if isinstance(e, StructurerError):
        return HTTPException(422, f"{where}Could not turn the document into valid entries. {e}")
    raise e


def _keep(it: Intake, requester: str) -> dict:
    """Store the checked intake until its pull request is opened, and describe it for the page."""
    iid = uuid.uuid4().hex
    api.store().intakes.put(iid, it, requester)
    return {"id": iid, "doc": it.doc, "mode": it.mode,
            "drafts": [{**_entry_json(e), "flagged": it.flagged.get(e.id, [])} for e in it.drafts],
            "updates": [{"id": new.id, "before": _entry_json(old), "after": _entry_json(new)}
                        for old, new in it.updates],
            "conflicts": [{"entries": list(c.entries), "key": c.key, "values": list(c.values)}
                          for c in it.conflicts],
            "problems": it.problems, "warnings": it.warnings,
            "unchanged": it.unchanged, "revisions": it.revisions,
            "files": sorted(it.files), "pr_body": pr_body(it, requester or None),
            "can_submit": not it.blocked and github_pr.configured()}


@app.post("/api/intake")
async def intake(request: Request, file: UploadFile = File(...), requester: str = Form("")) -> dict:
    name, data = await _read_upload(file)
    try:  # the Gemini call blocks; keep the event loop free for other users
        it = await run_in_threadpool(run_intake, data, name, _kb_dir(), _model())
    except StructurerError as e:
        raise _http_error(e) from e
    return await run_in_threadpool(_keep, it, _requester(request, requester))  # storage may be remote


@app.post("/api/intake/bulk")
async def intake_bulk(request: Request, files: list[UploadFile] = File(...), requester: str = Form("")) -> dict:
    """Several documents, checked in the order given, for one pull request (okf_tools/bulk.py)."""
    if len(files) > bulk.MAX_DOCUMENTS:
        raise HTTPException(413, f"Upload at most {bulk.MAX_DOCUMENTS} documents at a time")
    documents = [await _read_upload(f) for f in files]
    try:
        it = await run_in_threadpool(bulk.run_bulk, documents, _kb_dir(), _model())
    except bulk.BulkError as e:
        raise HTTPException(400, str(e)) from e
    except bulk.DocumentError as e:
        raise _http_error(e.cause, e.filename) from e
    except StructurerError as e:  # a batch of one runs without the wrapper
        raise _http_error(e) from e
    return await run_in_threadpool(_keep, it, _requester(request, requester))  # storage may be remote


@app.get("/api/submissions")
def submissions(n: str = "") -> dict:
    """Stage of the uploader's own PRs (numbers kept by the page): waiting, needs_decision, approved, live..."""
    try:
        numbers = list(dict.fromkeys(int(x) for x in n.split(",") if x.strip()))[:20]
    except ValueError:
        raise HTTPException(400, "n must be a comma-separated list of pull request numbers") from None
    if not github_pr.configured():
        return {"github": False, "submissions": []}
    return {"github": True, "submissions": github_pr.pr_status(numbers)}


@app.post("/api/intake/{iid}/pr")
def submit(iid: str, request: Request) -> dict:
    kept = api.store().intakes.get(iid)
    if kept is None:
        raise HTTPException(404, "Unknown or expired submission. Upload the document again.")
    it, requester = kept
    who = request.state.identity
    if who and who.email != requester:
        raise HTTPException(403, "Only the person who uploaded the document can open its pull request")
    if it.empty:
        raise HTTPException(409, "Nothing in this upload is new or changed, so there is no pull request to open")
    if it.blocked:
        raise HTTPException(409, "Fix the validation problems first")
    if not github_pr.configured():
        raise HTTPException(503, "GitHub is not configured on the server (GITHUB_TOKEN, GITHUB_REPO)")
    try:
        url = github_pr.open_pr(it, pr_body(it, requester or None))
    except github_pr.StaleBase as e:  # written for the uploader; nothing was changed
        raise HTTPException(409, str(e)) from e
    except Exception as e:  # surface a short reason, not a stack trace
        raise HTTPException(502, f"GitHub rejected the change: {type(e).__name__}") from e
    api.store().intakes.delete(iid)
    return {"url": url}
