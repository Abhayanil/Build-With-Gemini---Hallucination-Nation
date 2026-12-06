"""The read API a voice agent calls, as openapi/search-api.yaml describes it:

  GET  /search?q=&lang=&as_of=&limit=   entries in force on as_of that answer the question
  GET  /entry/{id}?as_of=               one entry, if it is in force on as_of
  POST /gaps                            a question the agent could not answer
  GET  /health

Mounted on the intake server (okf_tools/server.py). `as_of` defaults to today in
OKF_TIMEZONE (default Asia/Kolkata), because the people asking are in India.
"""
from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from okf import eligible
from okf_tools import gaps, storage
from okf_tools.search import corpus, entry_json, search

ROOT = Path(__file__).resolve().parents[1]
router = APIRouter()
_storage: storage.Storage | None = None


def kb_dir() -> Path:
    return Path(os.getenv("OKF_KB_DIR", ROOT / "kb"))


def today() -> date:
    return datetime.now(ZoneInfo(os.getenv("OKF_TIMEZONE") or "Asia/Kolkata")).date()


def store() -> storage.Storage:
    """The storage chosen by OKF_STORAGE, created on first use."""
    global _storage
    if _storage is None:
        _storage = storage.from_env()
    return _storage


def reset_store() -> None:
    """Forget the storage (settings changed; used by tests)."""
    global _storage
    _storage = None


@router.get("/search")
def search_entries(q: str = Query(min_length=1, max_length=500), lang: str = "en", as_of: date | None = None,
                   limit: int = Query(default=5, ge=1, le=10)) -> dict:
    day = as_of or today()
    return {"as_of": day.isoformat(), "hits": search(q, lang, day, kb_dir(), limit)}


@router.get("/entry/{entry_id}")
def get_entry(entry_id: str, as_of: date | None = None) -> dict:
    day = as_of or today()
    for e in corpus(kb_dir()):
        if e.id == entry_id and eligible(e, day):
            return entry_json(e)
    raise HTTPException(404, "Unknown entry, or not in force on that date")


class GapReport(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    lang: str = Field(min_length=1, max_length=20)
    as_of: date | None = None
    transcript_id: str | None = Field(default=None, max_length=100)


@router.post("/gaps", status_code=202)
def report_gap(report: GapReport) -> dict:
    try:
        gap = gaps.record(store().gaps, report.question, report.lang, as_of=report.as_of,
                          transcript_id=report.transcript_id, today=today())
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"gap_id": gap["id"], "count": gap["count"], "issue_url": gap["issue_url"]}


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "kb_entries": len(corpus(kb_dir())) if kb_dir().exists() else 0}
