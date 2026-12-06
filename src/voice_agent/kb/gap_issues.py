"""Turn questions Bolo could not answer into GitHub issues for the content team.

Every unanswered question is still logged in full by the knowledge base (`log_gap`: the
`gaps` collection in Firestore, or data/gaps.jsonl). This module adds the part a person
sees:

- The same question asked again (case, punctuation and spacing ignored) is one record
  with a count, not a new one.
- The first time a question is missed, an issue titled "Content missing: <question>" and
  labelled `content-missing` is opened. Asked again on a later day, the issue gets one
  comment a day with the new count, so popular gaps stand out.
- Only questions that name a product or fault code from knowledge/vocabulary.txt open an
  issue; small talk and out-of-scope questions stay in the log only.
- At most `gap_issues_per_day` new issues a day (India date), so a flood of nonsense from
  the public page cannot fill the tracker.
- The repository is public, so the issue shows the question with phone numbers, emails,
  device serials and names after a title masked. Masking is best effort; the full text
  stays only in the private log.

Nothing here may slow an answer down or break one: the reporter runs after the answer, in
the background, and every failure is logged and swallowed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import httpx

from voice_agent.clock import local_today
from voice_agent.config import Settings

logger = logging.getLogger(__name__)

LABEL = "content-missing"
TITLE_PREFIX = "Content missing: "
MAX_QUESTION = 500
API = "https://api.github.com"

# ------------------------------------------------------------------ text rules


def normalise(question: str) -> str:
    """What two askings of the same question share: no case, punctuation or extra spaces."""
    text = unicodedata.normalize("NFKC", question).casefold()
    text = "".join(" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in text)
    return re.sub(r"\s+", " ", text).strip()


def gap_key(question: str) -> str:
    return hashlib.sha256(normalise(question).encode()).hexdigest()[:16]


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Seven or more digits, allowing spaces, dots and dashes between them: phone numbers, ids.
_LONG_NUMBER = re.compile(r"(?<![\w])\+?\d(?:[\s.-]?\d){6,}(?![\w])")
# A token with letters and a run of three or more digits: device serials such as CP3-004512.
# Fault codes (E47) and product names (Pulse-12) have shorter digit runs and are kept.
_SERIAL = re.compile(
    r"\b(?=[A-Za-z0-9-]*\d{3})(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\b|"
    r"\b(?=[A-Za-z]*\d{3})[A-Za-z]+\d{3,}[A-Za-z0-9]*\b"
)
# A name right after a title or a word that introduces one.
_NAME_AFTER = re.compile(
    # The title in any case; a second name word only when it is capitalised.
    r"\b((?i:mr|mrs|ms|miss|dr|shri|smt|sri|patient|customer|caller|named|name is|called))\.?\s+"
    r"([A-Za-z][\w'-]*)((?:\s+[A-Z][\w'-]*)?)"
)
_NOT_A_NAME = {
    "a",
    "an",
    "the",
    "with",
    "who",
    "whose",
    "has",
    "had",
    "have",
    "is",
    "was",
    "are",
    "and",
    "or",
    "of",
    "in",
    "on",
    "at",
    "for",
    "to",
    "from",
    "says",
    "said",
    "asked",
    "complains",
    "reports",
    "needs",
    "wants",
    "can",
    "cannot",
    "can't",
    "will",
    "would",
    "should",
    "does",
    "did",
    "not",
    "no",
    "care",
    "support",
    "id",
    "number",
}


def mask(question: str) -> str:
    """The question as it may appear in a public issue."""
    text = _EMAIL.sub("[email]", question)
    text = _LONG_NUMBER.sub("[number]", text)
    text = _SERIAL.sub("[serial]", text)

    def name(match: re.Match[str]) -> str:
        if match.group(2).casefold() in _NOT_A_NAME:
            return match.group(0)
        return f"{match.group(1)} [name]"

    return _NAME_AFTER.sub(name, text)


_CODE = re.compile(r"\b[A-Za-z]\d{2,3}\b")


def load_terms(knowledge_dir: Path) -> tuple[str, ...]:
    """Product names and codes from knowledge/vocabulary.txt (empty if the file is missing)."""
    path = knowledge_dir / "vocabulary.txt"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    return tuple(line.strip() for line in lines if line.strip() and not line.startswith("#"))


def names_a_product(question: str, terms: tuple[str, ...]) -> bool:
    """True when the question mentions a known product, term or fault code."""
    folded = f" {normalise(question)} "
    if _CODE.search(question):
        return True
    return any(f" {normalise(term)} " in folded for term in terms if normalise(term))


# ------------------------------------------------------------------ records


class GapRecords(Protocol):
    """Where the per-question records and the daily count of new issues live."""

    def claim(self, key: str, record: dict[str, Any]) -> bool:
        """Store `record` under `key` if there is none yet. True if this call created it."""
        ...

    def get(self, key: str) -> dict[str, Any] | None: ...

    def put(self, key: str, record: dict[str, Any]) -> None: ...

    def take_daily_slot(self, day: str, limit: int) -> bool:
        """Count one new issue on `day`; False (and no count) once `limit` is reached."""
        ...


class LocalGapRecords:
    """One JSON file under data_dir (development)."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"gaps": {}, "days": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def claim(self, key: str, record: dict[str, Any]) -> bool:
        with self._lock:
            data = self._load()
            if key in data["gaps"]:
                return False
            data["gaps"][key] = record
            self._save(data)
            return True

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            return self._load()["gaps"].get(key)

    def put(self, key: str, record: dict[str, Any]) -> None:
        with self._lock:
            data = self._load()
            data["gaps"][key] = record
            self._save(data)

    def take_daily_slot(self, day: str, limit: int) -> bool:
        with self._lock:
            data = self._load()
            used = data["days"].get(day, 0)
            if used >= limit:
                return False
            data["days"] = {day: used + 1}  # only today's count is needed
            self._save(data)
            return True


class FirestoreGapRecords:
    """Collections `gap_issues` (one document per question) and `gap_issue_days` (hosting).

    Support-ticket issues reuse it with their own collections (voice_agent/ticketing).
    """

    def __init__(
        self, client: Any, records: str = "gap_issues", days: str = "gap_issue_days"
    ) -> None:
        self._gaps = client.collection(records)
        self._days = client.collection(days)

    def claim(self, key: str, record: dict[str, Any]) -> bool:
        from google.api_core.exceptions import AlreadyExists

        try:
            self._gaps.document(key).create(record)  # atomic: one instance wins
        except AlreadyExists:
            return False
        return True

    def get(self, key: str) -> dict[str, Any] | None:
        snapshot = self._gaps.document(key).get()
        return snapshot.to_dict() if snapshot.exists else None

    def put(self, key: str, record: dict[str, Any]) -> None:
        self._gaps.document(key).set(record)

    def take_daily_slot(self, day: str, limit: int) -> bool:
        # Read then write: two instances at the same moment can both take the last slot.
        # Acceptable for a cap whose job is to stop floods, not to count exactly.
        document = self._days.document(day)
        snapshot = document.get()
        used = (snapshot.to_dict() or {}).get("count", 0) if snapshot.exists else 0
        if used >= limit:
            return False
        document.set({"count": used + 1})
        return True


# ------------------------------------------------------------------ GitHub


class IssueTracker(Protocol):
    def open_issue(self, title: str, body: str, labels: list[str]) -> tuple[int, str]: ...

    def comment(self, number: int, body: str) -> None: ...


class GitHubIssues:
    """The two GitHub REST calls the reporter needs."""

    def __init__(self, token: str, repo: str, client: httpx.Client | None = None) -> None:
        self._repo = repo
        self._client = client or httpx.Client(
            base_url=API,
            timeout=15,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    def open_issue(self, title: str, body: str, labels: list[str]) -> tuple[int, str]:
        payload = {"title": title, "body": body, "labels": labels}
        response = self._client.post(f"/repos/{self._repo}/issues", json=payload)
        if response.status_code == 422 and labels:  # a label the token may not create
            response = self._client.post(
                f"/repos/{self._repo}/issues", json={"title": title, "body": body}
            )
        response.raise_for_status()
        issue = response.json()
        return int(issue["number"]), str(issue["html_url"])

    def comment(self, number: int, body: str) -> None:
        response = self._client.post(
            f"/repos/{self._repo}/issues/{number}/comments", json={"body": body}
        )
        response.raise_for_status()


# ------------------------------------------------------------------ reporter


@dataclass(frozen=True)
class Nearest:
    """An entry the search found for the question, below the bar for answering from it."""

    entry_id: str
    score: float


class GapReporter:
    """Records each unanswered question once and opens or updates its issue."""

    def __init__(
        self,
        records: GapRecords,
        tracker: IssueTracker | None,
        *,
        terms: tuple[str, ...],
        per_day: int = 20,
        min_score: float | None = None,
        today: Callable[[], date] = local_today,
    ) -> None:
        self._records = records
        self._tracker = tracker
        self._terms = terms
        self._per_day = per_day
        self._min_score = min_score
        self._today = today

    def report(self, question: str, *, language: str, nearest: list[Nearest] | None = None) -> None:
        """Record one unanswered question. Never raises."""
        try:
            self._report(question, language, nearest or [])
        except Exception:
            logger.exception("could not report the content gap")

    def _report(self, question: str, language: str, nearest: list[Nearest]) -> None:
        question = " ".join(question.split())[:MAX_QUESTION]
        if not normalise(question):
            return
        key, day = gap_key(question), self._today().isoformat()
        fresh = {
            "question": mask(question),
            "language": language[:20],
            "count": 1,
            "first_seen": day,
            "last_seen": day,
            "issue_number": None,
            "issue_url": None,
            "last_comment_day": day,
            "state": "new",
        }
        if self._records.claim(key, fresh):
            record = fresh
        else:
            record = self._records.get(key) or fresh
            record["count"] = int(record.get("count", 1)) + 1
            record["last_seen"] = day

        if record.get("issue_number"):
            if record.get("last_comment_day") != day and self._tracker is not None:
                self._tracker.comment(
                    int(record["issue_number"]),
                    f"Asked again: {record['count']} times in all, most recently on {day}.",
                )
                record["last_comment_day"] = day
        elif record.get("state") in ("new", "daily_limit", "error"):
            record["state"] = self._open(key, record, nearest, day)
        self._records.put(key, record)

    def _open(self, key: str, record: dict[str, Any], nearest: list[Nearest], day: str) -> str:
        """Open the issue if the question qualifies. Returns the record's new state."""
        if self._tracker is None:
            return "no_tracker"
        if not names_a_product(record["question"], self._terms):
            return "no_product"
        if not self._records.take_daily_slot(day, self._per_day):
            return "daily_limit"  # tried again the next time the question is asked
        try:
            number, url = self._tracker.open_issue(
                TITLE_PREFIX + _shorten(record["question"], 80),
                self._body(key, record, nearest),
                [LABEL],
            )
        except Exception:
            logger.exception("could not open the content-missing issue")
            return "error"
        record["issue_number"], record["issue_url"] = number, url
        return "issue_open"

    def _body(self, key: str, record: dict[str, Any], nearest: list[Nearest]) -> str:
        closest = [f"  - `{n.entry_id}`: {n.score:.2f}" for n in nearest[:3]]
        passed = self._min_score is not None and any(
            n.score >= self._min_score for n in nearest[:3]
        )
        if not closest:
            found = "- No entry came close."
        elif passed:  # the search found the entry, but it does not hold this answer
            found = (
                f"- Closest entries (at least one passed the {self._min_score:.2f} match bar, but "
                "none of them holds the answer):"
            )
        elif self._min_score is not None:
            found = f"- Closest entries (none reached the {self._min_score:.2f} needed to answer):"
        else:
            found = "- Closest entries:"
        fix = (
            "- A matching entry exists but lacks this answer: add it to that entry, or upload the "
            "document that has it."
            if passed
            else "- If an entry exists but was not found, the question may use different words: "
            "add them to the entry."
        )
        return "\n".join(
            [
                "Bolo could not answer this question from the approved knowledge.",
                "",
                f"> {record['question']}",
                "",
                f"- Language: `{record['language']}`",
                f"- First asked: {record['first_seen']}",
                found,
                *closest,
                f"- Gap id: `{key}`",
                "",
                "**What to do**",
                (
                    "- If the answer belongs in the knowledge base, upload the source document on the "
                    "Knowledge page (`/intake/` in the Bolo app) and put `Closes #<this issue>` in "
                    "its pull request."
                ),
                fix,
                "- If it is out of scope, close this issue.",
                "",
                (
                    "_This repository is public: phone numbers, emails, serials and names after a "
                    "title are masked. Repeats add a comment a day instead of a new issue._"
                ),
            ]
        )


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def build_gap_reporter(settings: Settings, min_score: float | None = None) -> GapReporter | None:
    """The reporter for these settings; None when it is turned off."""
    if not settings.gap_issues:
        return None
    if settings.storage_backend == "firestore":
        from voice_agent.firestore_client import make_firestore_client

        records: GapRecords = FirestoreGapRecords(make_firestore_client(settings))
    else:
        records = LocalGapRecords(settings.data_dir / "gap_issues.json")
    tracker = (
        GitHubIssues(settings.github_token, settings.github_repo)
        if settings.github_token and settings.github_repo
        else None
    )
    return GapReporter(
        records,
        tracker,
        terms=load_terms(settings.knowledge_dir),
        per_day=settings.gap_issues_per_day,
        min_score=min_score,
    )
