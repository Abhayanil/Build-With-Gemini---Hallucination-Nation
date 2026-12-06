"""Grounded answering: retrieve, draft from passages only, verify, then answer or log a gap."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from google import genai
from google.genai import types

from voice_agent.config import Settings
from voice_agent.contracts import (
    GroundedAnswer,
    KnowledgeBase,
    RetrievedChunk,
    Source,
    TextModel,
)
from voice_agent.genai_client import make_client

logger = logging.getLogger(__name__)

# Stable Flash model, listed for both the Gemini Developer API
# (https://ai.google.dev/gemini-api/docs/models) and Vertex AI
# (https://cloud.google.com/vertex-ai/generative-ai/docs/models).
DEFAULT_TEXT_MODEL = "gemini-3.8-flash"
# On Vertex AI, gemini-3.8-flash is served only from the "global" endpoint, which returned
# 504s after ~10 s in testing (Dec 2026). This model answers in about 1 s from asia-south1.
DEFAULT_VERTEX_TEXT_MODEL = "gemini-3.5-flash"

# Retrieval scores are similarities in [0, 1]; passages below this are treated as irrelevant.
DEFAULT_MIN_SCORE = (
    0.62  # Gemini embeddings: relevant passages score 0.72+, unrelated ones under 0.6
)

DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answerable": {"type": "boolean"},
        "answer": {"type": "string"},
        "used_passage_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answerable", "answer", "used_passage_ids"],
}

VERIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "supported": {"type": "boolean"},
        "unsupported_claims": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["supported", "unsupported_claims"],
}

_DRAFT_PROMPT = """\
You answer questions for field and support staff using ONLY the approved passages below.

Rules:
- Use only facts stated in the passages. No outside knowledge, no assumptions.
- If the passages do not contain the answer, set "answerable" to false and "answer" to "".
- Passages come from documents, resolved tickets, wiki pages and chat threads. When more than
  one passage is relevant, combine them into one coherent answer.
- Passages may cover different products. If the question does not name a product and the
  passages answer it for more than one, give the answer for each product and name the
  product with each value. Never mix one product's facts into another's.
- Otherwise write a short answer in plain English (1 to 3 sentences, suitable for being
  spoken aloud) and list in "used_passage_ids" the ids of every passage you relied on.

Question: {question}

Passages:
{passages}
"""

_VERIFY_PROMPT = """\
You are a strict fact checker. Decide whether EVERY claim in the draft answer is directly
supported by the passages below. Numbers, names, conditions and units must match exactly.
The draft must also actually address the question.

Set "supported" to true only if nothing in the draft goes beyond the passages. List each
claim that is not supported in "unsupported_claims".

Question: {question}

Draft answer: {answer}

Passages:
{passages}
"""


def _format_passages(passages: dict[str, RetrievedChunk]) -> str:
    return "\n\n".join(
        f"[{pid}] {chunk.title} (v{chunk.version}, source: {chunk.source_type})\n{chunk.text}"
        for pid, chunk in passages.items()
    )


# A number as written in an answer or a passage: digits, with "," or "." between digits.
_NUMBER = re.compile(r"[0-9]+(?:[.,][0-9]+)*")


def _numbers(text: str) -> set[str]:
    """Every number in the text, with thousands separators removed ("1,500" is "1500")."""
    return {match.replace(",", "") for match in _NUMBER.findall(text)}


def unsupported_numbers(answer: str, passages: dict[str, RetrievedChunk]) -> set[str]:
    """Numbers the answer states that appear nowhere in the passages it cites.

    A deterministic part of verification: a figure that is in no cited passage cannot be
    supported by them, so the draft can be refused without asking the verifier model. It
    never accepts anything: a draft that passes still goes to the verifier.
    """
    return _numbers(answer) - _numbers(_format_passages(passages))


def _sources(chunks: list[RetrievedChunk]) -> list[Source]:
    """One Source per entry, in first-use order."""
    seen: dict[str, Source] = {}
    for chunk in chunks:
        seen.setdefault(
            chunk.entry_id,
            Source(
                entry_id=chunk.entry_id,
                title=chunk.title,
                version=chunk.version,
                path=chunk.path,
                source_type=chunk.source_type,
                source_ref=chunk.source_ref,
            ),
        )
    return list(seen.values())


class GroundedAnswerer:
    """Answers only from approved passages, and only after a verifier pass."""

    def __init__(
        self,
        kb: KnowledgeBase,
        text_model: TextModel,
        *,
        verifier_model: TextModel | None = None,
        number_check: bool = False,
        top_k: int = 4,
        min_score: float = DEFAULT_MIN_SCORE,
    ) -> None:
        self._kb = kb
        self._text_model = text_model
        # The verifier can be a cheaper model than the one that drafts. It is never
        # skipped for an answer that is spoken: no verdict, no answer.
        self._verifier_model = verifier_model or text_model
        self._number_check = number_check
        self._top_k = top_k
        self._min_score = min_score

    async def answer(self, question: str, *, language: str, session_id: str) -> GroundedAnswer:
        try:
            result = await self._pipeline(question)
        except Exception:
            logger.exception("answer pipeline failed")
            result = GroundedAnswer(answered=False, reason="The answer pipeline failed.")
        if not result.answered:
            await self._log_gap(question, language=language, session_id=session_id)
        return result

    async def _pipeline(self, question: str) -> GroundedAnswer:
        # Whole entries, not single sections: the section that matched best is not always
        # the one that holds the fact.
        chunks = await asyncio.to_thread(
            self._kb.search, question, top_k=self._top_k, whole_entries=True
        )
        relevant = [c for c in chunks if c.score >= self._min_score]
        if not relevant:
            return GroundedAnswer(answered=False, reason="No relevant approved passage found.")
        passages = {f"P{i}": chunk for i, chunk in enumerate(relevant, start=1)}

        draft = await self._text_model.generate_json(
            _DRAFT_PROMPT.format(question=question, passages=_format_passages(passages)),
            schema=DRAFT_SCHEMA,
        )
        answer = str(draft.get("answer") or "").strip()
        used_ids = [pid for pid in draft.get("used_passage_ids") or [] if pid in passages]
        if not draft.get("answerable") or not answer:
            return GroundedAnswer(
                answered=False, reason="The approved passages do not contain the answer."
            )
        if not used_ids:
            return GroundedAnswer(answered=False, reason="The draft answer cited no passage.")
        used = {pid: passages[pid] for pid in dict.fromkeys(used_ids)}

        if self._number_check and (missing := unsupported_numbers(answer, used)):
            # Refusing is always safe, and it saves the verifier call.
            logger.info("draft refused before the verifier: numbers not in passages %s", missing)
            return GroundedAnswer(
                answered=False, reason="The draft answer failed verification against its sources."
            )
        verdict = await self._verifier_model.generate_json(
            _VERIFY_PROMPT.format(
                question=question, answer=answer, passages=_format_passages(used)
            ),
            schema=VERIFY_SCHEMA,
        )
        if verdict.get("supported") is not True or verdict.get("unsupported_claims"):
            return GroundedAnswer(
                answered=False, reason="The draft answer failed verification against its sources."
            )
        return GroundedAnswer(answered=True, answer=answer, sources=_sources(list(used.values())))

    async def _log_gap(self, question: str, *, language: str, session_id: str) -> None:
        try:
            await asyncio.to_thread(
                self._kb.log_gap, question, language=language, session_id=session_id
            )
        except Exception:
            logger.exception("could not log content gap")


class GeminiTextModel:
    """`contracts.TextModel` backed by google-genai structured JSON output."""

    def __init__(
        self, settings: Settings, *, model: str = "", client: genai.Client | None = None
    ) -> None:
        self._settings = settings
        default = DEFAULT_VERTEX_TEXT_MODEL if settings.use_vertexai else DEFAULT_TEXT_MODEL
        self._model = model or settings.text_model or default
        self._client = client

    async def generate_json(self, prompt: str, *, schema: dict[str, Any]) -> dict[str, Any]:
        if self._client is None:  # created lazily so the app can start unconfigured
            self._client = make_client(
                self._settings, location=self._settings.text_location or None
            )
        response = await self._client.aio.models.generate_content(
            model=self._model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_json_schema=schema,
                # These are short extraction and checking tasks; thinking adds
                # seconds of latency before the agent can speak.
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        data = json.loads(response.text or "")
        if not isinstance(data, dict):
            raise TypeError("text model did not return a JSON object")
        return data


def verifier_from_settings(settings: Settings) -> TextModel | None:
    """The separate verifier model if VERIFIER_MODEL names one; None: use the text model."""
    if not settings.verifier_model:
        return None
    return GeminiTextModel(settings, model=settings.verifier_model)
