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
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from google.genai import types

from voice_agent.config import Settings
from voice_agent.contracts import KnowledgeBase, TextModel, TicketStore
from voice_agent.genai_client import make_client
from voice_agent.live import usage
from voice_agent.live.answering import GroundedAnswerer
from voice_agent.live.prompts import build_system_instruction
from voice_agent.live.tools import Emit, ToolDispatcher, live_tools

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

# Speech-synthesis locale per language hint ("auto" and unknown hints leave it unset).
# Konkani and Bhojpuri are not on Gemini Live's language list, so they get no locale: the
# model is asked for them in the system instruction and picks the closest voice it has.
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


LOOKUP_TOOL = "answer_from_knowledge"
HOLDING_INSTRUCTION = (
    "The lookup is running and takes a few seconds. Right now, say one very short holding "
    "phrase aloud in the user's language, such as 'One moment, let me check.' Say nothing "
    "about the answer. Then immediately call answer_from_knowledge again with the same "
    "question to get the result."
)


GENERIC_ERROR = "The agent ran into a problem and the session ended."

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
        self, *, audio: types.Blob | None = None, text: str | None = None
    ) -> None: ...

    async def send_tool_response(
        self, *, function_responses: list[types.FunctionResponse]
    ) -> None: ...

    def receive(self) -> AsyncIterator[types.LiveServerMessage]: ...


Connect = Callable[[str, types.LiveConnectConfig], AbstractAsyncContextManager[Any]]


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


def build_live_config(language: str) -> types.LiveConnectConfig:
    locale = _SPEECH_LOCALES.get(language)
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=build_system_instruction(language),
        tools=live_tools(),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(language_code=locale) if locale else None,
    )


class _Bridge:
    def __init__(
        self, websocket: BrowserSocket, upstream: Upstream, tools: ToolDispatcher, emit: Emit
    ) -> None:
        self._ws = websocket
        self.emit = emit
        self._upstream = upstream
        self._tools = tools
        self._tool_tasks: dict[str, asyncio.Task[None]] = {}
        # Holding-phrase guard: has the agent said anything aloud in the current turn, and
        # is a knowledge lookup already running for it?
        self._spoke_this_turn = False
        # Lookups started but not yet answered to the model, by question.
        self._lookups: dict[str, asyncio.Task[dict[str, Any]]] = {}

    async def run(self) -> None:
        """Relay both directions until either side ends; never leaves tasks behind."""
        up = asyncio.create_task(self._uplink(), name="live-uplink")
        down = asyncio.create_task(self._downlink(), name="live-downlink")
        try:
            await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            pending = [up, down, *self._tool_tasks.values()]
            pending.extend(self._lookups.values())
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        if down.done() and not down.cancelled():
            if down.exception() is not None:
                raise down.exception()  # type: ignore[misc]
            raise SessionError("The voice session was closed by the model service.")
        if not up.cancelled() and up.exception() is not None:
            logger.info("browser connection failed: %r", up.exception())

    # -- browser -> Gemini ---------------------------------------------------

    async def _uplink(self) -> None:
        while True:
            message = await self._ws.receive()
            if message.get("type") == "websocket.disconnect":
                return
            if (audio := message.get("bytes")) is not None:
                usage.record_audio_in(len(audio))
                await self._upstream.send_realtime_input(
                    audio=types.Blob(data=audio, mime_type=INPUT_AUDIO_MIME)
                )
            elif (raw := message.get("text")) is not None:
                frame = _parse_frame(raw)
                kind = frame.get("type")
                if kind == "end":
                    return
                if kind == "text" and isinstance(frame.get("text"), str):
                    text = frame["text"].strip()
                    if len(text) > MAX_TEXT_CHARS:
                        await self.emit(
                            {
                                "type": "notice",
                                "message": "That message is too long. Keep it under "
                                f"{MAX_TEXT_CHARS} characters.",
                            }
                        )
                    elif text:
                        self._tools.confirmations.user_said(text)
                        await self._upstream.send_realtime_input(text=text)
                elif kind == "confirm" and isinstance(frame.get("id"), str):
                    await self._confirm_pressed(frame["id"], accept=frame.get("accept") is True)

    # -- Gemini -> browser ---------------------------------------------------

    async def _downlink(self) -> None:
        # The SDK's receive() iterator ends after each completed turn, so loop over it.
        # An iteration that yields nothing means the upstream is closed.
        while True:
            received = False
            async for message in self._upstream.receive():
                received = True
                await self._handle(message)
            if not received:
                return

    async def _handle(self, message: types.LiveServerMessage) -> None:
        usage.record_live_message(message)
        if content := message.server_content:
            if content.interrupted:
                self._end_turn()
                await self.emit({"type": "interrupted"})
            if content.model_turn:
                for part in content.model_turn.parts or []:
                    if part.inline_data and part.inline_data.data:
                        self._spoke_this_turn = True
                        self._tools.confirmations.agent_spoke()
                        await self._ws.send_bytes(part.inline_data.data)
            if content.input_transcription and content.input_transcription.text:
                self._tools.confirmations.user_said(content.input_transcription.text)
            await self._transcript("user", content.input_transcription)
            await self._transcript("agent", content.output_transcription)
            if content.turn_complete:
                self._end_turn()
                await self.emit({"type": "turn_complete"})
        if message.tool_call:
            for call in message.tool_call.function_calls or []:
                task = asyncio.create_task(self._run_tool(call))
                key = call.id or uuid.uuid4().hex
                self._tool_tasks[key] = task
                task.add_done_callback(lambda _t, key=key: self._tool_tasks.pop(key, None))
        if message.tool_call_cancellation:
            for call_id in message.tool_call_cancellation.ids or []:
                if task := self._tool_tasks.get(call_id):
                    task.cancel()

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
        if not accept:
            await self.emit({"type": "confirm_done", "id": proposal_id, "outcome": "declined"})
        # Tell the model what the user chose, as if they had said it.
        await self._upstream.send_realtime_input(
            text="Yes, go ahead." if accept else "No, cancel that."
        )

    def _end_turn(self) -> None:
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
        """
        if call.name != LOOKUP_TOOL:
            return await self._tools.dispatch(call.name or "", call.args)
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

    async def _run_tool(self, call: types.FunctionCall) -> None:
        # Runs as its own task so audio, transcripts and barge-in keep flowing meanwhile.
        try:
            result = await self._dispatch(call)
            await self._upstream.send_tool_response(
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


async def _wait_for_start(websocket: BrowserSocket) -> str | None:
    """Return the language hint from the `start` frame, or None if the browser left."""
    message = await websocket.receive()
    if message.get("type") == "websocket.disconnect":
        return None
    frame = _parse_frame(message.get("text") or "")
    if frame.get("type") != "start":
        raise SessionError('The first frame must be {"type": "start"}.')
    language = frame.get("language")
    return language if isinstance(language, str) and language else "auto"


async def _warn_before_limit(emit: Emit, limit: float) -> None:
    """Send one `notice` shortly before the time limit, if the session lasts that long."""
    lead = SESSION_WARNING_SECONDS
    if limit <= lead:
        return
    await asyncio.sleep(limit - lead)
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
    connect: Connect | None = None,
) -> None:
    """Serve one browser connection on `/ws/live` from accept to close.

    `connect` is the test seam for the Gemini Live connection; leave it unset in production.
    """
    await websocket.accept()

    async def emit(event: dict[str, Any]) -> None:
        await websocket.send_text(json.dumps(event))

    try:
        language = await _wait_for_start(websocket)
        if language is None:
            return
        if connect is None:
            if not settings.genai_configured:
                raise SessionError(
                    "Gemini is not configured on the server. Set GOOGLE_GENAI_USE_VERTEXAI=true "
                    "and GOOGLE_CLOUD_PROJECT (Vertex AI), or GEMINI_API_KEY."
                )
            connect = gemini_connect(settings)

        session_id = uuid.uuid4().hex
        usage.start_session(session_id, live_model=default_live_model(settings))
        dispatcher = ToolDispatcher(
            kb, tickets, GroundedAnswerer(kb, text_model), session_id, language, emit
        )
        async with connect(default_live_model(settings), build_live_config(language)) as upstream:
            limit = settings.max_session_seconds
            await emit({"type": "ready", "session_id": session_id, "max_seconds": limit})
            warning = asyncio.create_task(_warn_before_limit(emit, limit), name="live-limit")
            try:
                # Hard cap: a Live session bills per second of audio, so never let one run on.
                async with asyncio.timeout(limit):
                    await _Bridge(websocket, upstream, dispatcher, emit).run()
            except TimeoutError:
                raise SessionLimitReached(
                    f"Session time limit reached ({limit} seconds). "
                    "Start a new session to continue."
                ) from None
            finally:
                warning.cancel()
                await asyncio.gather(warning, return_exceptions=True)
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
