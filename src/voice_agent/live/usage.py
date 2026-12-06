"""Usage accounting: what each voice session consumed, as structured log lines.

Three kinds of line are written, each one JSON object (see docs/unit-economics.md):

- `text_call`: token counts of one text-model call (the draft or the verify step).
- `live_message`: token counts from one Gemini Live server message that carried them.
- `session_total`: one line when a voice session ends, with the sums and the audio seconds.

The lines hold counts, model names and the random session id only. They never hold
questions, answers, transcripts, credentials or the cloud project id. Recording must never
break a session, so every public function here swallows its own errors.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("voice_agent.usage")

# The browser protocol fixes both formats (docs/contracts.md): 16-bit mono PCM,
# 16 kHz from the microphone and 24 kHz from the model.
INPUT_BYTES_PER_SECOND = 16_000 * 2
OUTPUT_BYTES_PER_SECOND = 24_000 * 2

# google.genai.types.GenerateContentResponseUsageMetadata field -> name in the log line.
_TEXT_FIELDS = {
    "prompt_token_count": "prompt_tokens",
    "candidates_token_count": "output_tokens",
    "thoughts_token_count": "thoughts_tokens",
    "cached_content_token_count": "cached_tokens",
    "total_token_count": "total_tokens",
}
# google.genai.types.UsageMetadata (Live API) field -> name in the log line.
_LIVE_FIELDS = {
    "prompt_token_count": "prompt_tokens",
    "response_token_count": "response_tokens",
    "tool_use_prompt_token_count": "tool_use_prompt_tokens",
    "thoughts_token_count": "thoughts_tokens",
    "cached_content_token_count": "cached_tokens",
    "total_token_count": "total_tokens",
}
_LIVE_MODALITY_FIELDS = {
    "prompt_tokens_details": "prompt_tokens_by_modality",
    "response_tokens_details": "response_tokens_by_modality",
}


class _StdoutHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        # Looked up on each call, so a redirected stdout is respected. Callers catch errors.
        print(self.format(record), file=sys.stdout, flush=True)


def _install_handler() -> None:
    """Print usage lines to stdout as bare JSON when nothing else handles logging.

    The app does not configure logging, and Python then drops INFO records. Cloud Run
    reads a JSON line on stdout as a structured log entry. When the root logger has
    handlers (a logging setup, or pytest), those get the record and this one stays quiet.
    """
    if any(isinstance(h, _StdoutHandler) for h in logger.handlers):
        return
    handler = _StdoutHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.addFilter(lambda _record: not logging.getLogger().handlers)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


_install_handler()


@dataclass
class SessionUsage:
    """Running totals for one voice session."""

    session_id: str
    live_model: str = ""
    started: float = field(default_factory=time.monotonic)
    audio_in_bytes: int = 0
    audio_out_bytes: int = 0
    lookups: int = 0
    text_calls: int = 0
    text: Counter[str] = field(default_factory=Counter)
    live_messages: int = 0
    live: Counter[str] = field(default_factory=Counter)
    live_modalities: dict[str, Counter[str]] = field(default_factory=dict)
    live_last_total_tokens: int = 0

    def summary(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "live_model": self.live_model,
            "duration_seconds": round(time.monotonic() - self.started, 1),
            "audio_in_seconds": round(self.audio_in_bytes / INPUT_BYTES_PER_SECOND, 1),
            "audio_out_seconds": round(self.audio_out_bytes / OUTPUT_BYTES_PER_SECOND, 1),
            "lookups": self.lookups,
            "text_calls": self.text_calls,
            "text": {name: self.text[name] for name in _TEXT_FIELDS.values()},
            "live_usage_messages": self.live_messages,
            # Sums over the usage messages. If the Live API reports running totals rather
            # than per-turn counts, use live_last_total_tokens instead (docs/unit-economics.md).
            "live": {
                **{name: self.live[name] for name in _LIVE_FIELDS.values()},
                **{name: dict(counts) for name, counts in sorted(self.live_modalities.items())},
            },
            "live_last_total_tokens": self.live_last_total_tokens,
        }


_current: ContextVar[SessionUsage | None] = ContextVar("voice_agent_session_usage", default=None)


def _emit(kind: str, fields: dict[str, Any]) -> None:
    logger.info(json.dumps({"severity": "INFO", "event": "usage", "kind": kind, **fields}))


def _count(value: Any) -> int:
    """A token count from the SDK: an int, or None when the service did not report it."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _counts(metadata: Any, fields: dict[str, str]) -> dict[str, int]:
    return {name: _count(getattr(metadata, attr, None)) for attr, name in fields.items()}


def _by_modality(details: Any) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for item in details or []:
        modality = getattr(item, "modality", None)
        name = str(getattr(modality, "value", modality) or "MODALITY_UNSPECIFIED")
        counts[name] += _count(getattr(item, "token_count", None))
    return dict(counts)


def start_session(session_id: str, *, live_model: str = "") -> SessionUsage:
    """Begin accounting for the voice session running in the current task.

    Tasks and threads started from this task afterwards see the same session, so the text
    calls made by a tool task are added to it without passing anything along.
    """
    session = SessionUsage(session_id=session_id, live_model=live_model)
    _current.set(session)
    return session


def end_session() -> None:
    """Write the session's total line. Does nothing if no session was started."""
    session = _current.get()
    if session is None:
        return
    _current.set(None)
    try:
        _emit("session_total", session.summary())
    except Exception:
        logger.debug("could not write the session usage total", exc_info=True)


def record_lookup() -> None:
    """Count one knowledge lookup: one search of the index, so one query embedding."""
    if (session := _current.get()) is not None:
        session.lookups += 1


def record_audio_in(byte_count: int) -> None:
    """Count microphone audio relayed to the Live session."""
    if (session := _current.get()) is not None:
        session.audio_in_bytes += byte_count


def record_text_call(model: str, usage_metadata: Any) -> None:
    """Log one text-model call from `GenerateContentResponse.usage_metadata` (may be None)."""
    try:
        counts = _counts(usage_metadata, _TEXT_FIELDS)
        session = _current.get()
        if session is not None:
            session.text_calls += 1
            session.text.update(counts)
        _emit(
            "text_call",
            {
                "session_id": session.session_id if session else None,
                "model": model,
                "reported": usage_metadata is not None,
                **counts,
            },
        )
    except Exception:
        logger.debug("could not record text usage", exc_info=True)


def record_live_message(message: Any) -> None:
    """Count the audio in one `LiveServerMessage` and log its `usage_metadata`, if any."""
    try:
        session = _current.get()
        content = getattr(message, "server_content", None)
        turn = getattr(content, "model_turn", None)
        if session is not None and turn is not None:
            for part in getattr(turn, "parts", None) or []:
                data = getattr(getattr(part, "inline_data", None), "data", None)
                if data:
                    session.audio_out_bytes += len(data)

        metadata = getattr(message, "usage_metadata", None)
        if metadata is None:
            return
        counts = _counts(metadata, _LIVE_FIELDS)
        modalities = {
            name: _by_modality(getattr(metadata, attr, None))
            for attr, name in _LIVE_MODALITY_FIELDS.items()
        }
        if session is not None:
            session.live_messages += 1
            session.live.update(counts)
            session.live_last_total_tokens = counts["total_tokens"]
            for name, by_modality in modalities.items():
                session.live_modalities.setdefault(name, Counter()).update(by_modality)
        _emit(
            "live_message",
            {
                "session_id": session.session_id if session else None,
                "model": session.live_model if session else "",
                **counts,
                **modalities,
            },
        )
    except Exception:
        logger.debug("could not record live usage", exc_info=True)
