"""Questions the voice agent could not answer (POST /gaps in openapi/search-api.yaml).

A gap holds the question text, its language, the date it was asked about and an optional
opaque transcript id. Nothing else: no audio, no names, no caller details.

The same question asked again (same text once case, punctuation and spacing are ignored)
adds to the count on the first record instead of making a new one.

By default a gap is only recorded (a local file, or Firestore with OKF_STORAGE=cloud). With
OKF_GAPS_ISSUES=1 and GitHub configured, the first sighting of a question also opens a
GitHub issue labelled `gap`, so a maintainer sees what the knowledge base is missing.
"""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from datetime import date

from okf_tools import github_pr
from okf_tools.storage import Docs

COLLECTION = "gaps"
MAX_QUESTION = 500


def normalise(question: str) -> str:
    """The text two askings of the same question share: no case, punctuation or extra spaces."""
    text = unicodedata.normalize("NFKC", question).casefold()
    text = "".join(" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in text)
    return re.sub(r"\s+", " ", text).strip()


def gap_id(question: str) -> str:
    return hashlib.sha256(normalise(question).encode()).hexdigest()[:16]


def issues_enabled() -> bool:
    return os.getenv("OKF_GAPS_ISSUES", "").strip().lower() in ("1", "true", "yes") and github_pr.configured()


def _open_issue(gap: dict) -> str | None:
    body = "\n".join([
        "The voice agent could not answer this question from the knowledge base.", "",
        f"> {gap['question']}", "",
        f"- Language: `{gap['lang']}`",
        *([f"- Asked about the date: {gap['as_of']}"] if gap.get("as_of") else []),
        *([f"- Transcript id: `{gap['transcript_id']}`"] if gap.get("transcript_id") else []),
        "", "If the answer belongs in the knowledge base, submit the source document through intake.",
        "", "Opened by okf-poc from POST /gaps."])
    try:
        issue = github_pr._call("POST", f"/repos/{os.environ['GITHUB_REPO']}/issues",
                                {"title": f"KB gap: {gap['question'][:80]}", "body": body, "labels": ["gap"]})
        return issue.get("html_url")
    except Exception:  # the gap is recorded either way; the issue is a convenience
        return None


def record(docs: Docs, question: str, lang: str, *, as_of: date | None = None,
           transcript_id: str | None = None, today: date | None = None) -> dict:
    """Record one unanswered question and return its record (with `count`)."""
    question = " ".join(question.split())[:MAX_QUESTION]
    if not normalise(question):
        raise ValueError("the question is empty")
    gid, day = gap_id(question), (today or date.today()).isoformat()
    # Read then write: two instances recording the same question at the same moment can
    # lose one count. Acceptable for a tally that guides what to write next.
    gap = docs.get(COLLECTION, gid)
    if gap is None:
        gap = {"id": gid, "question": question, "lang": lang[:20], "count": 1,
               "first_seen": day, "last_seen": day, "issue_url": None,
               "as_of": as_of.isoformat() if as_of else None,
               "transcript_id": transcript_id[:100] if transcript_id else None}
        if issues_enabled():
            gap["issue_url"] = _open_issue(gap)
    else:
        gap["count"] += 1
        gap["last_seen"] = day
    docs.set(COLLECTION, gid, gap)
    return gap
