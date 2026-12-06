"""Server side of the browser WebSocket protocol, bridged to a Gemini Live session.

See docs/contracts.md for the browser protocol. The Gemini connection sits behind the
`Connect` seam so tests can drive the bridge with a fake upstream.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from google.genai import types

from voice_agent.config import Settings
from voice_agent.contracts import KnowledgeBase, TextModel, TicketStore
from voice_agent.genai_client import make_client
from voice_agent.kb.gap_issues import GapReporter
from voice_agent.live import usage
from voice_agent.live.answering import GroundedAnswerer
from voice_agent.live.prompts import LANGUAGE_NAMES, build_system_instruction
from voice_agent.live.tools import Emit, ToolDispatcher, live_tools
from voice_agent.workflows.engine import PlanEngine

logger = logging.getLogger(__name__)

# Gemini Developer API: https://ai.google.dev/gemini-api/docs/models (Live API guides).
DEFAULT_LIVE_MODEL = "gemini-4-live"
# Vertex AI: https://cloud.google.com/vertex-ai/generative-ai/docs/live-api (GA, recommended).
DEFAULT_VERTEX_LIVE_MODEL = "gemini-3.8-live"

INPUT_AUDIO_MIME = "audio/pcm;rate=16000"

# Typed messages are short questions. The browser input stops at this length too; anything
# longer comes from another client and is dropped, so nobody can paste a document or a long
# "ignore your instructions" prompt into the session.
MAX_TEXT_CHARS = 500

# Speech-synthesis locale per language hint. "auto" gets none: the agent follows whatever
# language is spoken, and pinning the voice to one locale is untested with real speech.
# Konkani and Bhojpuri are not on Gemini Live's language list, so they (and unknown
# hints) get no locale either: the model is asked for them in the system
# instruction and picks the closest voice it has.
_SPEECH_LOCALES = {
    "hi": "hi-IN",
    "kn": "kn-IN",
    "ta": "ta-IN",
    "en": "en-IN",
    "mr": "mr-IN",
    "bn": "bn-IN",
    "ml": "ml-IN",
    "or": "or-IN",
}

# Languages the speech recogniser is told to expect when the hint does not name one it
# knows: the ones the users mix. Otherwise it gets the hinted language and Indian English,
# because serials, codes and product names are said in English in every language.
_TRANSCRIPTION_DEFAULT = ("hi-IN", "kn-IN", "ta-IN", "en-IN")

# The recogniser gets at most this many terms from knowledge/vocabulary.txt.
MAX_VOCABULARY_TERMS = 100
VOCABULARY_FILE = "vocabulary.txt"

# Voice profiles the browser can ask for in the `start` frame. "auto" (the settings default)
# sends no turn-detection tuning at all, so the Live API uses its own defaults.
VOICE_PROFILES = ("quiet", "noisy", "ptt")

# Waits before each try to resume a dropped Live connection. After the last one the session
# ends with an error.
RECONNECT_DELAYS: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0)

# A session longer than this can outgrow the model's context window, so the window slides.
COMPRESS_ABOVE_SECONDS = 900

# A resumption handle is an opaque token from the Live API; anything longer is not one.
MAX_HANDLE_CHARS = 4096


LOOKUP_TOOL = "answer_from_knowledge"
HOLDING_INSTRUCTION = (
    "The lookup is running and takes a few seconds. Right now, say one very short holding "
    "phrase aloud in the user's language, such as 'One moment, let me check.' Say nothing "
    "about the answer. Then immediately call answer_from_knowledge again with the same "
    "question to get the result."
)


GENERIC_ERROR = "The agent ran into a problem and the session ended."

# False barge-in: the agent was interrupted, and this long afterwards nobody has said or
# typed anything, so it was a noise and not a person.
FALSE_BARGE_IN_SECONDS = 1.5
# Words that arrived this shortly before the interruption count as its cause: a typed
# message is recorded just before the model reports that it stopped.
BARGE_IN_LOOKBACK_SECONDS = 1.0
GO_ON_INSTRUCTION = (
    "(Note from the system, not from the user: you stopped speaking because of a noise. "
    "Nobody said anything and nothing was agreed to. Say only 'Sorry, go on.' in the "
    "user's language, then wait for the user.)"
)

# The browser is told this long before the session time limit closes the session.
SESSION_WARNING_SECONDS = 30.0


class SessionError(Exception):
    """A session failure whose message was written here and is safe to show in the browser."""


class SessionLimitReached(SessionError):
    """The session ran for `max_session_seconds`. Expected, so the browser gets a code."""


class BrowserSocket(Protocol):
    """The part of `fastapi.WebSocket` the bridge uses."""

    async def accept(self) -> None: ...
    async def receive(self) -> Mapping[str, Any]: ...
    async def send_text(self, data: str) -> None: ...
    async def send_bytes(self, data: bytes) -> None: ...
    async def close(self, code: int = 1000) -> None: ...


class Upstream(Protocol):
    """The part of `google.genai.live.AsyncSession` the bridge uses."""

    async def send_realtime_input(
        self,
        *,
        audio: types.Blob | None = None,
        text: str | None = None,
        audio_stream_end: bool | None = None,
        activity_start: types.ActivityStart | None = None,
        activity_end: types.ActivityEnd | None = None,
    ) -> None: ...

    async def send_tool_response(
        self, *, function_responses: list[types.FunctionResponse]
    ) -> None: ...

    def receive(self) -> AsyncIterator[types.LiveServerMessage]: ...


Connect = Callable[[str, types.LiveConnectConfig], AbstractAsyncContextManager[Any]]

# Opens a Live connection; given a resumption handle, it resumes that session.
OpenUpstream = Callable[[str | None], AbstractAsyncContextManager[Any]]


def default_live_model(settings: Settings) -> str:
    if settings.live_model:
        return settings.live_model
    return DEFAULT_VERTEX_LIVE_MODEL if settings.use_vertexai else DEFAULT_LIVE_MODEL


def gemini_connect(settings: Settings) -> Connect:
    """The real seam implementation: `client.aio.live.connect` (Vertex AI or API key)."""
    client = make_client(settings, location=settings.live_location or None)

    def connect(model: str, config: types.LiveConnectConfig) -> AbstractAsyncContextManager[Any]:
        return client.aio.live.connect(model=model, config=config)

    return connect


def realtime_input_config(profile: str) -> types.RealtimeInputConfig | None:
    """Turn detection for a voice profile; None leaves the Live API's own defaults.

    - quiet: react fast, for a desk or a headset.
    - noisy: a ward, a workshop or a roadside. Speech has to be clearer to start a turn, so
      a cough or a clatter does not cut the agent off, and a pause of up to 900 ms (reading
      a serial number off a label) does not end the turn.
    - ptt: hold-to-talk. The server's detection is off; the browser marks each utterance
      with `activity_start` and `activity_end`, so background voices never start a turn.
    """
    if profile == "ptt":
        detection = types.AutomaticActivityDetection(disabled=True)
    elif profile == "noisy":
        detection = types.AutomaticActivityDetection(
            disabled=False,
            start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
            end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
            prefix_padding_ms=300,
            silence_duration_ms=900,
        )
    elif profile == "quiet":
        detection = types.AutomaticActivityDetection(
            disabled=False,
            start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
            end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
            prefix_padding_ms=100,
            silence_duration_ms=600,
        )
    else:
        return None
    return types.RealtimeInputConfig(
        automatic_activity_detection=detection,
        # Talking over the agent (or pressing the talk button) always interrupts it.
        activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
        turn_coverage=types.TurnCoverage.TURN_INCLUDES_ONLY_ACTIVITY,
    )


def transcription_languages(language: str) -> list[str]:
    """BCP-47 codes the recogniser should expect for a language hint."""
    locale = _SPEECH_LOCALES.get(language)
    if language == "auto" or locale is None:
        return list(_TRANSCRIPTION_DEFAULT)
    return list(dict.fromkeys([locale, "en-IN"]))


@lru_cache(maxsize=4)
def _read_vocabulary(path: Path, _modified: float) -> tuple[str, ...]:
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    terms = dict.fromkeys(line for line in lines if line and not line.startswith("#"))
    return tuple(terms)[:MAX_VOCABULARY_TERMS]


def load_vocabulary(knowledge_dir: Path) -> tuple[str, ...]:
    """Product names, model numbers and codes for the recogniser, from the file that
    `scripts/build_vocabulary.py` writes. Empty when the file is missing or unreadable.

    Read again only when the file changes, so a knowledge update reaches the next session
    without a restart.
    """
    path = Path(knowledge_dir) / VOCABULARY_FILE
    try:
        return _read_vocabulary(path, path.stat().st_mtime)
    except (OSError, UnicodeError):
        logger.warning("no usable %s; sessions run without custom vocabulary", path)
        return ()


def input_transcription_config(
    language: str, vocabulary: Sequence[str] | None
) -> types.AudioTranscriptionConfig:
    """How the user's speech is transcribed.

    `vocabulary` None is the plain config (the Live API detects the language itself).
    Otherwise the recogniser is told which languages to expect and which terms to
    favour; both fields exist on `AudioTranscriptionConfig` in google-genai 3.7.
    """
    if vocabulary is None:
        return types.AudioTranscriptionConfig()
    return types.AudioTranscriptionConfig(
        language_codes=transcription_languages(language),
        custom_vocabulary=list(vocabulary)[:MAX_VOCABULARY_TERMS] or None,
    )


def build_live_config(
    language: str,
    profile: str = "auto",
    *,
    resumption: bool = False,
    handle: str | None = None,
    compress: bool = False,
    vocabulary: Sequence[str] | None = None,
) -> types.LiveConnectConfig:
    """Connection config. `handle` resumes an earlier session instead of starting a new one.

    `vocabulary` (a list, possibly empty) turns the transcription hints on; None leaves
    transcription on the Live API's defaults.
    """
    locale = _SPEECH_LOCALES.get(language)
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=build_system_instruction(language),
        tools=live_tools(),
        input_audio_transcription=input_transcription_config(language, vocabulary),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(language_code=locale) if locale else None,
        realtime_input_config=realtime_input_config(profile),
        # Asking for resumption makes the server send handles. Without them a dropped
        # connection or a GoAway loses the whole conversation.
        session_resumption=types.SessionResumptionConfig(handle=handle) if resumption else None,
        context_window_compression=(
            types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow())
            if compress
            else None
        ),
    )


@dataclass(frozen=True)
class BridgeOptions:
    """Per-session choices, resolved from the settings and the `start` frame."""

    session_id: str
    profile: str = "auto"
    resumable: bool = False
    max_seconds: float = 180
    idle_seconds: float = 0  # 0: never close for inactivity
    holding_tone: bool = False  # the browser covers a silent lookup; no second model pass
    vad_gate: bool = False  # the browser stops sending audio while nobody speaks
    go_on_reply: bool = True  # say "Sorry, go on" once after a false barge-in


class _Bridge:
    def __init__(
        self,
        websocket: BrowserSocket,
        open_upstream: OpenUpstream,
        tools: ToolDispatcher,
        emit: Emit,
        options: BridgeOptions,
        *,
        resume_handle: str | None = None,
    ) -> None:
        self._ws = websocket
        self.emit = emit
        self._open = open_upstream
        self._options = options
        self._tools = tools
        # The Live connection in use; None while it is being opened or reopened.
        self._upstream: Upstream | None = None
        self._ready = asyncio.Event()
        # Latest resumption handle from the server, or the one the browser came back with.
        self._resume_handle = resume_handle
        self._failures = 0  # reconnects since the conversation last moved
        self._leaving = False  # the server sent GoAway: move to a new connection soon
        self._turn_open = False
        self._last_activity = 0.0
        # Hold-to-talk: the button is down (between activity_start and activity_end).
        self._talking = False
        # Audio has gone upstream since the last audio_stream_end.
        self._audio_open = False
        self._tool_tasks: dict[str, asyncio.Task[None]] = {}
        # Holding-phrase guard: has the agent said anything aloud in the current turn, and
        # is a knowledge lookup already running for it?
        self._spoke_this_turn = False
        # Lookups started but not yet answered to the model, by question.
        self._lookups: dict[str, asyncio.Task[dict[str, Any]]] = {}
        # False barge-in: when the user was last heard (spoken, typed or a button), the
        # check running after the latest interruption, how many interruptions turned out
        # to be noise, and whether the agent has already apologised for one.
        self._heard_at = float("-inf")
        self._barge_check: asyncio.Task[None] | None = None
        self._false_barge_ins = 0
        self._said_go_on = False

    async def run(self) -> None:
        """Relay both directions until either side ends; never leaves tasks behind.

        Returns when the browser ends the session. Raises when the Live connection is lost
        for good, the time limit is reached, or the session sat idle for too long.
        """
        up = asyncio.create_task(self._uplink(), name="live-uplink")
        watchers = [
            asyncio.create_task(self._serve_upstream(), name="live-upstream"),
            asyncio.create_task(self._limit_watch(), name="live-limit"),
        ]
        if self._options.idle_seconds > 0:
            watchers.append(asyncio.create_task(self._idle_watch(), name="live-idle"))
        try:
            await asyncio.wait({up, *watchers}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            pending = [up, *watchers, *self._tool_tasks.values()]
            pending.extend(self._lookups.values())
            if self._barge_check is not None:
                pending.append(self._barge_check)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        for task in watchers:
            if not task.cancelled() and task.exception() is not None:
                raise task.exception()  # type: ignore[misc]
        if not up.cancelled() and up.exception() is not None:
            logger.info("browser connection failed: %r", up.exception())

    # -- session guards ------------------------------------------------------

    def _touch(self) -> None:
        """Someone said or did something: the session is in use."""
        self._last_activity = asyncio.get_running_loop().time()

    def _heard(self) -> None:
        """The user said, typed or pressed something."""
        self._heard_at = asyncio.get_running_loop().time()
        self._touch()

    async def _limit_watch(self) -> None:
        # Hard cap: a Live session bills per second of audio, so never let one run on.
        await self._ready.wait()
        limit = self._options.max_seconds
        lead = SESSION_WARNING_SECONDS if limit > SESSION_WARNING_SECONDS else 0.0
        await asyncio.sleep(limit - lead)
        if lead:
            await _warn_before_limit(self.emit, lead)
            await asyncio.sleep(lead)
        raise SessionLimitReached(
            f"Session time limit reached ({self._options.max_seconds:g} seconds). "
            "Start a new session to continue."
        )

    async def _idle_watch(self) -> None:
        """End a session nobody is using, long before the hard cap.

        An open session is billed for the audio it streams even when nobody speaks, and a
        forgotten tab would otherwise run to the time limit. Raw microphone audio is not
        activity. Words the model heard, typed text, button presses, the agent speaking
        and tools running are.
        """
        await self._ready.wait()
        limit = self._options.idle_seconds
        while True:
            if self._tool_tasks or self._upstream is None:
                self._touch()  # busy or reconnecting: not the user's silence
            quiet = asyncio.get_running_loop().time() - self._last_activity
            if quiet >= limit:
                raise SessionError(
                    f"Session closed after {limit:g} seconds without activity. "
                    "Start a new session to continue."
                )
            await asyncio.sleep(limit - quiet)

    # -- browser -> Gemini ---------------------------------------------------

    async def _send(self, **realtime_input: Any) -> bool:
        """Send realtime input upstream. False if there is no working connection right now.

        A failed send is not fatal here: the downlink sees the same broken connection and
        decides whether to resume or to end the session.
        """
        upstream = self._upstream
        if upstream is None:
            return False
        try:
            await upstream.send_realtime_input(**realtime_input)
        except Exception:
            logger.info("could not send to the live connection", exc_info=True)
            return False
        return True

    async def _uplink(self) -> None:
        while True:
            message = await self._ws.receive()
            if message.get("type") == "websocket.disconnect":
                return
            if (audio := message.get("bytes")) is not None:
                await self._audio(audio)
            elif (raw := message.get("text")) is not None:
                frame = _parse_frame(raw)
                kind = frame.get("type")
                if kind == "end":
                    return
                if kind == "text" and isinstance(frame.get("text"), str):
                    await self._typed(frame["text"].strip())
                elif kind == "confirm" and isinstance(frame.get("id"), str):
                    await self._confirm_pressed(frame["id"], accept=frame.get("accept") is True)
                elif kind == "audio_end":
                    await self._audio_end()
                elif kind in ("activity_start", "activity_end"):
                    await self._activity(started=kind == "activity_start")
                elif kind == "ping":
                    await self._pong(frame.get("t"))

    async def _pong(self, sent_at: Any) -> None:
        """Answer the browser's round-trip probe. Not activity: it keeps nothing open."""
        number = isinstance(sent_at, (int, float)) and not isinstance(sent_at, bool)
        await self.emit({"type": "pong", "t": sent_at if number else None})

    async def _audio(self, audio: bytes) -> None:
        # Hold-to-talk: audio outside a press belongs to no turn, so it is not sent (or
        # billed). While reconnecting, audio is dropped too: stale speech helps nobody.
        if self._options.profile == "ptt" and not self._talking:
            return
        if await self._send(audio=types.Blob(data=audio, mime_type=INPUT_AUDIO_MIME)):
            usage.record_audio_in(len(audio))
            self._audio_open = True

    async def _audio_end(self) -> None:
        """The browser's voice gate closed: it sends no audio until someone speaks again.

        The Live API is told that the stream paused, so it flushes what it has buffered.
        In hold-to-talk `activity_end` does that job.
        """
        if self._audio_open and self._options.profile != "ptt":
            self._audio_open = False
            await self._send(audio_stream_end=True)

    async def _activity(self, *, started: bool) -> None:
        """The hold-to-talk button went down or up.

        Ignored unless the session runs that profile: activity signals are only valid
        while the Live API's own detection is off. Repeats are ignored as well.
        """
        if self._options.profile != "ptt" or started == self._talking:
            return
        if started:
            self._heard()
            self._talking = await self._send(activity_start=types.ActivityStart())
        else:
            self._talking = False
            await self._send(activity_end=types.ActivityEnd())

    async def _typed(self, text: str) -> None:
        if len(text) > MAX_TEXT_CHARS:
            await self.emit(
                {
                    "type": "notice",
                    "message": "That message is too long. Keep it under "
                    f"{MAX_TEXT_CHARS} characters.",
                }
            )
        elif text:
            self._heard()
            self._tools.confirmations.user_said(text)
            if not await self._send(text=text):
                await self.emit(
                    {
                        "type": "notice",
                        "message": "The agent is reconnecting. Send that again in a moment.",
                    }
                )

    # -- Gemini -> browser ---------------------------------------------------

    def _can_resume(self) -> bool:
        return self._options.resumable and self._resume_handle is not None and self._ready.is_set()

    async def _serve_upstream(self) -> None:
        """Keep a Live connection open for the session, resuming it when it drops.

        The first connection must succeed. After that, a GoAway from the server, a closed
        connection or a connection error leads to a new connection that resumes from the
        latest handle, so the conversation carries on. Never returns: it raises when the
        session cannot continue.
        """
        while True:
            planned = False
            try:
                async with self._open(self._resume_handle) as upstream:
                    self._upstream = upstream
                    await self._announce()
                    planned = await self._downlink(upstream)
            except SessionError:
                raise
            except Exception:
                if not self._can_resume():
                    raise
                logger.warning("live connection lost; resuming the session", exc_info=True)
            finally:
                self._upstream = None
                self._reset_connection_state()
            if not self._can_resume():
                raise SessionError("The voice session was closed by the model service.")
            if self._failures >= len(RECONNECT_DELAYS):
                raise SessionError(
                    "The connection to the voice service was lost. Start a new session to continue."
                )
            # A planned move (GoAway) happens at once; a retry after a failure backs off.
            delay = 0.0 if planned and self._failures == 0 else RECONNECT_DELAYS[self._failures]
            self._failures += 1
            await self.emit({"type": "status", "state": "reconnecting"})
            await asyncio.sleep(delay)

    async def _announce(self) -> None:
        if self._ready.is_set():
            await self.emit({"type": "status", "state": "resumed"})
            return
        await self.emit(
            {
                "type": "ready",
                "session_id": self._options.session_id,
                "max_seconds": self._options.max_seconds,
                "profile": self._options.profile,
                "vad_gate": self._options.vad_gate,
            }
        )
        self._touch()
        self._ready.set()

    def _reset_connection_state(self) -> None:
        """Whatever was in flight on a connection is gone with it."""
        self._end_turn()
        self._leaving = False
        self._talking = False
        self._audio_open = False
        if self._barge_check is not None:
            self._barge_check.cancel()
            self._barge_check = None

    async def _downlink(self, upstream: Upstream) -> bool:
        """Relay one connection's messages until it ends.

        Returns True when the server asked us to move (GoAway) and now is a good moment,
        False when the connection closed.
        """
        # The SDK's receive() iterator ends after each completed turn, so loop over it.
        # An iteration that yields nothing means the upstream is closed.
        while True:
            received = False
            async for message in upstream.receive():
                received = True
                await self._handle(message, upstream)
                # Move between turns, so no answer is cut off half way. If the turn never
                # ends, the server closes the connection and the close path resumes.
                if self._leaving and not self._turn_open:
                    return True
            if not received:
                return False

    async def _handle(self, message: types.LiveServerMessage, upstream: Upstream) -> None:
        usage.record_live_message(message)
        update = message.session_resumption_update
        if update and update.resumable and update.new_handle and self._options.resumable:
            self._resume_handle = update.new_handle
            # The browser keeps it too, to come back after its own connection drops.
            await self.emit({"type": "resumption", "handle": update.new_handle})
        if message.go_away is not None:
            logger.info("live connection closes in %s; moving", message.go_away.time_left)
            self._leaving = self._can_resume()
        if content := message.server_content:
            if content.interrupted:
                self._end_turn()
                await self.emit({"type": "interrupted"})
                self._watch_barge_in()
            if content.model_turn:
                for part in content.model_turn.parts or []:
                    if part.inline_data and part.inline_data.data:
                        self._spoke_this_turn = True
                        self._in_turn()
                        self._tools.confirmations.agent_spoke()
                        await self._ws.send_bytes(part.inline_data.data)
            if content.input_transcription and content.input_transcription.text:
                self._in_turn()
                self._heard()
                self._tools.confirmations.user_said(content.input_transcription.text)
            await self._transcript("user", content.input_transcription)
            await self._transcript("agent", content.output_transcription)
            if content.turn_complete:
                self._end_turn()
                await self.emit({"type": "turn_complete"})
        if message.tool_call:
            self._in_turn()
            for call in message.tool_call.function_calls or []:
                task = asyncio.create_task(self._run_tool(call, upstream))
                key = call.id or uuid.uuid4().hex
                self._tool_tasks[key] = task
                task.add_done_callback(lambda _t, key=key: self._tool_tasks.pop(key, None))
        if message.tool_call_cancellation:
            for call_id in message.tool_call_cancellation.ids or []:
                if task := self._tool_tasks.get(call_id):
                    task.cancel()

    def _watch_barge_in(self) -> None:
        """The agent was just interrupted: check shortly whether anyone was speaking.

        Not in hold-to-talk, where only the button interrupts.
        """
        if self._options.profile == "ptt":
            return
        if self._barge_check is not None:
            self._barge_check.cancel()
        at = asyncio.get_running_loop().time()
        self._barge_check = asyncio.create_task(self._check_barge_in(at), name="live-barge-in")

    async def _check_barge_in(self, interrupted_at: float) -> None:
        """Count an interruption nobody followed up as noise, and recover from the first.

        A cough or a slammed door can stop the agent mid-answer, and then both sides wait.
        If no words arrive within `FALSE_BARGE_IN_SECONDS`, the browser is told (it keeps
        the count) and the agent is asked, once per session, to say "Sorry, go on". It is
        not asked when it has already started to answer something, and never twice: a
        room that keeps interrupting must not make it apologise on a loop.
        """
        await asyncio.sleep(FALSE_BARGE_IN_SECONDS)
        if self._heard_at >= interrupted_at - BARGE_IN_LOOKBACK_SECONDS:
            return
        self._false_barge_ins += 1
        try:
            await self.emit({"type": "false_barge_in", "count": self._false_barge_ins})
            if self._options.go_on_reply and not self._said_go_on and not self._turn_open:
                # Sent as text the model reads. It is not the user's words, so the
                # confirmation gate is not told about it.
                self._said_go_on = await self._send(text=GO_ON_INSTRUCTION)
        except Exception:  # the browser may be gone; the session ends elsewhere
            logger.info("could not report a false barge-in", exc_info=True)

    def _in_turn(self) -> None:
        """The conversation is moving on this connection."""
        self._turn_open = True
        self._failures = 0
        self._touch()

    async def _transcript(self, role: str, transcription: types.Transcription | None) -> None:
        if transcription is None or not (transcription.text or transcription.finished):
            return
        await self.emit(
            {
                "type": "transcript",
                "role": role,
                "text": transcription.text or "",
                "final": bool(transcription.finished),
            }
        )

    async def _confirm_pressed(self, proposal_id: str, *, accept: bool) -> None:
        """The Confirm or Cancel button on the browser's confirmation card."""
        if not self._tools.confirmations.press(proposal_id, accept=accept):
            await self.emit(
                {"type": "notice", "message": "That request is no longer waiting for an answer."}
            )
            return
        self._heard()
        if not accept:
            await self.emit({"type": "confirm_done", "id": proposal_id, "outcome": "declined"})
        # Tell the model what the user chose, as if they had said it.
        await self._send(text="Yes, go ahead." if accept else "No, cancel that.")

    def _end_turn(self) -> None:
        self._turn_open = False
        self._spoke_this_turn = False
        for lookup in self._lookups.values():
            lookup.cancel()
        self._lookups.clear()

    async def _dispatch(self, call: types.FunctionCall) -> dict[str, Any]:
        """Run a tool call, making sure the user never waits for a lookup in silence.

        The prompt asks for a holding phrase before a knowledge lookup, but the model does
        not always say one. If it calls the lookup without having spoken in this turn, the
        lookup starts in the background and the model is told to speak first and call
        again; the second call returns the same lookup's result, so no time is lost.

        A running lookup is reused only for the question it was started with: a call
        with a different question gets its own lookup, never another question's answer.

        That second call is one more billed pass over the whole conversation. With
        `holding_tone` the lookup is answered on the first call instead, and the browser
        is told to cover the wait with a short tone, so the user still does not sit in
        silence. Nothing is kept between calls in that mode, so answers cannot cross.
        """
        if call.name != LOOKUP_TOOL:
            return await self._tools.dispatch(call.name or "", call.args)
        if self._options.holding_tone:
            if not self._spoke_this_turn:
                await self.emit({"type": "holding"})
            return await self._tools.dispatch(LOOKUP_TOOL, call.args)
        args = call.args or {}
        question = " ".join(str(args.get("question") or "").casefold().split())
        # The same question about another day is another lookup.
        question += f"@{args.get('as_of') or ''}"
        if question not in self._lookups:
            self._lookups[question] = asyncio.create_task(
                self._tools.dispatch(LOOKUP_TOOL, call.args)
            )
            if not self._spoke_this_turn:
                return {"status": "lookup_started", "instruction": HOLDING_INSTRUCTION}
        return await self._lookups.pop(question)

    async def _run_tool(self, call: types.FunctionCall, upstream: Upstream) -> None:
        # Runs as its own task so audio, transcripts and barge-in keep flowing meanwhile.
        # The response goes to the connection the call came from: after a reconnect that
        # call no longer exists, and the send fails harmlessly.
        try:
            result = await self._dispatch(call)
            await upstream.send_tool_response(
                function_responses=[
                    types.FunctionResponse(id=call.id, name=call.name, response=result)
                ]
            )
        except Exception:
            logger.exception("could not complete tool call %s", call.name)


def _parse_frame(raw: str) -> dict[str, Any]:
    try:
        frame = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return frame if isinstance(frame, dict) else {}


@dataclass(frozen=True)
class _Start:
    """What the browser asked for in its `start` frame."""

    language: str
    profile: str | None  # None: use the server's default profile
    resume: str | None  # resumption handle from an earlier connection


async def _wait_for_start(websocket: BrowserSocket) -> _Start | None:
    """Return the `start` frame's choices, or None if the browser left."""
    message = await websocket.receive()
    if message.get("type") == "websocket.disconnect":
        return None
    frame = _parse_frame(message.get("text") or "")
    if frame.get("type") != "start":
        raise SessionError('The first frame must be {"type": "start"}.')
    language, profile, resume = frame.get("language"), frame.get("profile"), frame.get("resume")
    return _Start(
        # Only known codes: the hint is stored with every gap and tip, so nothing else gets in.
        language=language if isinstance(language, str) and language in LANGUAGE_NAMES else "auto",
        profile=profile if isinstance(profile, str) and profile in VOICE_PROFILES else None,
        resume=resume if isinstance(resume, str) and 0 < len(resume) <= MAX_HANDLE_CHARS else None,
    )


async def _warn_before_limit(emit: Emit, lead: float) -> None:
    """Tell the browser the session ends in `lead` seconds."""
    seconds = round(lead)
    with contextlib.suppress(Exception):  # the browser may already be gone
        await emit(
            {
                "type": "notice",
                "code": "session_ending",
                "seconds_left": seconds,
                "message": f"This session ends in {seconds} seconds. "
                "Start a new session to continue after that.",
            }
        )


async def run_live_session(
    websocket: BrowserSocket,
    *,
    settings: Settings,
    kb: KnowledgeBase,
    tickets: TicketStore,
    text_model: TextModel,
    verifier_model: TextModel | None = None,
    connect: Connect | None = None,
    plans: PlanEngine | None = None,
    gap_reporter: GapReporter | None = None,
) -> None:
    """Serve one browser connection on `/ws/live` from accept to close.

    `verifier_model` checks draft answers when it is set; otherwise `text_model` does.
    `connect` is the test seam for the Gemini Live connection; leave it unset in production.
    """
    await websocket.accept()

    async def emit(event: dict[str, Any]) -> None:
        await websocket.send_text(json.dumps(event))

    try:
        started = await _wait_for_start(websocket)
        if started is None:
            return
        if connect is None:
            if not settings.genai_configured:
                raise SessionError(
                    "Gemini is not configured on the server. Set GOOGLE_GENAI_USE_VERTEXAI=true "
                    "and GOOGLE_CLOUD_PROJECT (Vertex AI), or GEMINI_API_KEY."
                )
            connect = gemini_connect(settings)

        language = started.language
        session_id = uuid.uuid4().hex
        usage.start_session(session_id, live_model=default_live_model(settings))
        answerer = GroundedAnswerer(
            kb,
            text_model,
            verifier_model=verifier_model,
            number_check=settings.verifier_number_check,
            gap_reporter=gap_reporter,
        )
        dispatcher = ToolDispatcher(kb, tickets, answerer, session_id, language, emit, plans)
        profile = started.profile or settings.voice_profile
        resumable = settings.live_session_resumption
        model = default_live_model(settings)
        open_live = connect
        # None: no transcription hints. A list (even an empty one): language codes and
        # these terms go to the recogniser.
        vocabulary: list[tuple[str, ...] | None] = [
            load_vocabulary(settings.knowledge_dir) if settings.transcription_hints else None
        ]

        def live_config(handle: str | None) -> types.LiveConnectConfig:
            return build_live_config(
                language,
                profile,
                resumption=resumable,
                handle=handle,
                compress=settings.max_session_seconds > COMPRESS_ABOVE_SECONDS,
                vocabulary=vocabulary[0],
            )

        @contextlib.asynccontextmanager
        async def open_upstream(handle: str | None) -> AsyncIterator[Any]:
            async with contextlib.AsyncExitStack() as stack:
                upstream = None
                if vocabulary[0] is not None:
                    # Whether a given Live model accepts the hints is not known ahead of
                    # time. If the connection cannot be set up with them, the session
                    # goes on without them rather than not at all.
                    try:
                        upstream = await stack.enter_async_context(
                            open_live(model, live_config(handle))
                        )
                    except Exception:
                        logger.warning(
                            "live setup failed with transcription hints; retrying without",
                            exc_info=True,
                        )
                        vocabulary[0] = None
                if upstream is None:
                    upstream = await stack.enter_async_context(
                        open_live(model, live_config(handle))
                    )
                yield upstream

        options = BridgeOptions(
            session_id=session_id,
            profile=profile,
            resumable=resumable,
            max_seconds=settings.max_session_seconds,
            idle_seconds=settings.idle_close_seconds,
            holding_tone=settings.holding_guard == "tone",
            # Hold-to-talk already sends audio only while the button is down.
            vad_gate=settings.client_vad_gate and profile != "ptt",
            go_on_reply=settings.false_barge_in_reply,
        )
        await _Bridge(
            websocket,
            open_upstream,
            dispatcher,
            emit,
            options,
            resume_handle=started.resume if resumable else None,
        ).run()
    except Exception as exc:
        logger.warning("live session ended with an error", exc_info=True)
        # Only messages written in this module go to the browser. Anything else (a Gemini
        # or Vertex AI error, say) can name the cloud project, model or file paths, so the
        # detail stays in the server log.
        event = {
            "type": "error",
            "message": str(exc) if isinstance(exc, SessionError) else GENERIC_ERROR,
        }
        if isinstance(exc, SessionLimitReached):
            event["code"] = "session_limit"
        with contextlib.suppress(Exception):  # the browser may already be gone
            await emit(event)
    finally:
        usage.end_session()
        with contextlib.suppress(Exception):
            await websocket.close()
