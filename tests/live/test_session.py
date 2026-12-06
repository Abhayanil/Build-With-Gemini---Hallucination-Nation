from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from conftest import DRAFT_OK, VERIFIED, FakeKB, FakeTextModel, FakeTickets, chunk
from google.genai import types

from voice_agent.config import Settings
from voice_agent.live import run_live_session
from voice_agent.live import session as session_module
from voice_agent.live.prompts import build_system_instruction
from voice_agent.live.session import (
    DEFAULT_LIVE_MODEL,
    DEFAULT_VERTEX_LIVE_MODEL,
    GENERIC_ERROR,
    GO_ON_INSTRUCTION,
    MAX_TEXT_CHARS,
    MAX_VOCABULARY_TERMS,
    build_live_config,
    default_live_model,
    load_vocabulary,
    transcription_languages,
)

TURN_END = types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))
CLOSED = object()


class FakeWebSocket:
    """Stands in for fastapi.WebSocket: scripted inbound frames, recorded outbound ones."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sent: asyncio.Queue[dict[str, Any] | bytes] = asyncio.Queue()
        self.accepted = False
        self.closed = False

    def push_json(self, **frame: Any) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": json.dumps(frame)})

    def push_bytes(self, data: bytes) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "bytes": data})

    def disconnect(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect", "code": 1001})

    async def accept(self) -> None:
        self.accepted = True

    async def receive(self) -> dict[str, Any]:
        return await self.inbox.get()

    async def send_text(self, data: str) -> None:
        self.sent.put_nowait(json.loads(data))

    async def send_bytes(self, data: bytes) -> None:
        self.sent.put_nowait(data)

    async def close(self, code: int = 1000) -> None:
        self.closed = True

    async def next(self) -> dict[str, Any] | bytes:
        return await asyncio.wait_for(self.sent.get(), timeout=2)

    async def next_of_type(self, kind: str) -> dict[str, Any]:
        while True:
            frame = await self.next()
            if isinstance(frame, dict) and frame["type"] == kind:
                return frame


class FakeUpstream:
    """Mimics genai AsyncSession: receive() ends after each completed turn."""

    def __init__(self) -> None:
        self.outbox: asyncio.Queue[Any] = asyncio.Queue()
        self.audio: asyncio.Queue[types.Blob] = asyncio.Queue()
        self.texts: asyncio.Queue[str] = asyncio.Queue()
        self.tool_responses: asyncio.Queue[list[types.FunctionResponse]] = asyncio.Queue()
        # audio_stream_end, activity_start and activity_end, in the order they were sent.
        self.signals: asyncio.Queue[str] = asyncio.Queue()
        self.model: str | None = None
        self.config: types.LiveConnectConfig | None = None
        self.configs: list[types.LiveConnectConfig] = []  # one per connection opened
        self.exited = False
        self.closed = False

    @asynccontextmanager
    async def connect(self, model: str, config: types.LiveConnectConfig):
        self.model, self.config = model, config
        self.configs.append(config)
        self.closed = False
        try:
            yield self
        finally:
            self.exited = True

    def push(self, *messages: Any) -> None:
        for message in messages:
            self.outbox.put_nowait(message)

    async def send_realtime_input(
        self,
        *,
        audio: types.Blob | None = None,
        text: str | None = None,
        audio_stream_end: bool | None = None,
        activity_start: types.ActivityStart | None = None,
        activity_end: types.ActivityEnd | None = None,
    ) -> None:
        if audio is not None:
            self.audio.put_nowait(audio)
        if text is not None:
            self.texts.put_nowait(text)
        if audio_stream_end:
            self.signals.put_nowait("audio_stream_end")
        if activity_start is not None:
            self.signals.put_nowait("activity_start")
        if activity_end is not None:
            self.signals.put_nowait("activity_end")

    async def send_tool_response(self, *, function_responses: list[types.FunctionResponse]) -> None:
        self.tool_responses.put_nowait(function_responses)

    async def receive(self) -> AsyncIterator[types.LiveServerMessage]:
        while not self.closed:
            message = await self.outbox.get()
            if message is CLOSED:
                # A closed connection stays closed: later receive() calls yield nothing.
                self.closed = True
                return
            if isinstance(message, Exception):
                raise message
            yield message
            if message.server_content and message.server_content.turn_complete:
                return


def content(**kwargs: Any) -> types.LiveServerMessage:
    return types.LiveServerMessage(server_content=types.LiveServerContent(**kwargs))


def spoken_audio() -> types.LiveServerMessage:
    audio = types.Part(inline_data=types.Blob(data=b"\x10\x20", mime_type="audio/pcm"))
    return content(model_turn=types.Content(parts=[audio]))


def lookup_call(
    call_id: str, question: str = "Return window?", **more: str
) -> types.LiveServerMessage:
    args = {"question": question, **more}
    call = types.FunctionCall(id=call_id, name="answer_from_knowledge", args=args)
    return types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[call]))


def start(
    ws: FakeWebSocket,
    upstream: FakeUpstream | None,
    *,
    kb: FakeKB | None = None,
    tickets: FakeTickets | None = None,
    text_model: FakeTextModel | None = None,
    settings: Settings | None = None,
) -> asyncio.Task[None]:
    return asyncio.create_task(
        run_live_session(
            ws,
            settings=settings
            or Settings(_env_file=None, gemini_api_key="", google_genai_use_vertexai=False),
            kb=kb or FakeKB(),
            tickets=tickets or FakeTickets(),
            text_model=text_model or FakeTextModel(),
            connect=upstream.connect if upstream else None,
        )
    )


async def finish(task: asyncio.Task[None]) -> None:
    await asyncio.wait_for(task, timeout=2)
    current = asyncio.current_task()
    leaked = [t for t in asyncio.all_tasks() if t is not current and not t.done()]
    assert leaked == []


async def test_start_opens_upstream_then_sends_ready():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="hi")
    task = start(ws, upstream)

    ready = await ws.next()
    assert ready["type"] == "ready" and ready["session_id"]
    assert ws.accepted
    assert upstream.model == DEFAULT_LIVE_MODEL
    config = upstream.config
    assert config.response_modalities == [types.Modality.AUDIO]
    assert config.input_audio_transcription is not None
    assert config.output_audio_transcription is not None
    assert "Hindi" in config.system_instruction
    assert config.speech_config.language_code == "hi-IN"
    names = [d.name for d in config.tools[0].function_declarations]
    assert "answer_from_knowledge" in names and "create_ticket" in names

    ws.push_json(type="end")
    await finish(task)
    assert ws.closed and upstream.exited
    assert ws.sent.empty()  # a clean end is not an error


async def test_vertex_ai_uses_its_own_default_model_and_settings_override():
    vertex = Settings(_env_file=None, google_genai_use_vertexai=True, google_cloud_project="p")
    assert default_live_model(vertex) == DEFAULT_VERTEX_LIVE_MODEL
    assert default_live_model(vertex.model_copy(update={"live_model": "x-live"})) == "x-live"

    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="auto")
    task = start(ws, upstream, settings=vertex)
    await ws.next_of_type("ready")
    assert upstream.model == DEFAULT_VERTEX_LIVE_MODEL
    ws.disconnect()
    await finish(task)


async def test_auto_language_leaves_the_voice_locale_unset():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="auto")
    task = start(ws, upstream)
    await ws.next_of_type("ready")
    assert upstream.config.speech_config is None  # the agent follows the spoken language
    ws.disconnect()
    await finish(task)


@pytest.mark.parametrize(
    ("code", "name", "locale"),
    [
        ("hi", "Hindi", "hi-IN"),
        ("mr", "Marathi", "mr-IN"),
        ("bn", "Bengali", "bn-IN"),
        ("ml", "Malayalam", "ml-IN"),
        ("or", "Odia", "or-IN"),
        ("kok", "Konkani", None),
        ("bho", "Bhojpuri", None),
    ],
)
def test_live_config_per_language(code, name, locale):
    config = build_live_config(code)
    assert f"The user prefers {name}." in config.system_instruction
    if locale is None:
        assert config.speech_config is None
    else:
        assert config.speech_config.language_code == locale


@pytest.mark.parametrize("language", ["xx", 5, ["hi"], "a" * 1000, "", "HI"])
async def test_unknown_language_hint_becomes_auto(language):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language=language)
    task = start(ws, upstream)
    await ws.next_of_type("ready")
    assert upstream.config.speech_config is None
    assert "The user prefers" not in upstream.config.system_instruction
    ws.disconnect()
    await finish(task)


def test_language_lists_match_web_client():
    import re as _re
    from pathlib import Path

    from voice_agent.live.prompts import LANGUAGE_NAMES

    web = Path(__file__).resolve().parents[2] / "web"
    listed = _re.search(r"const LANGUAGES = \[([^\]]*)\]", (web / "app.js").read_text()).group(1)
    in_app = set(_re.findall(r'"([a-z]+)"', listed)) - {"auto"}
    radios = set(_re.findall(r'name="lang" value="([a-z]+)"', (web / "index.html").read_text()))
    assert in_app == set(LANGUAGE_NAMES) == radios - {"auto"}


def test_a_language_the_live_api_has_no_voice_for_gets_no_locale():
    for language in ("kok", "bho", "xx"):
        assert build_live_config(language).speech_config is None
    # "auto" follows whatever is spoken, so the voice is not pinned to one language.
    assert build_live_config("auto").speech_config is None


async def test_browser_audio_and_text_are_forwarded_up():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="auto")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    ws.push_bytes(b"\x01\x02\x03\x04")
    ws.push_json(type="text", text="What is the return window?")
    blob = await asyncio.wait_for(upstream.audio.get(), timeout=2)
    assert blob.data == b"\x01\x02\x03\x04"
    assert blob.mime_type == "audio/pcm;rate=16000"
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "What is the return window?"

    ws.disconnect()
    await finish(task)
    assert ws.closed and upstream.exited


async def test_model_output_is_relayed_down_across_turns():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    audio = types.Content(
        role="model",
        parts=[types.Part(inline_data=types.Blob(data=b"\x10\x20", mime_type="audio/pcm"))],
    )
    upstream.push(
        content(input_transcription=types.Transcription(text="return window?")),
        content(model_turn=audio),
        content(output_transcription=types.Transcription(text="Thirty days.", finished=True)),
        content(interrupted=True),
        TURN_END,
        content(model_turn=audio),  # second turn: receive() must be re-entered
        TURN_END,
    )

    assert await ws.next() == {
        "type": "transcript",
        "role": "user",
        "text": "return window?",
        "final": False,
    }
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == {
        "type": "transcript",
        "role": "agent",
        "text": "Thirty days.",
        "final": True,
    }
    assert await ws.next() == {"type": "interrupted"}
    assert await ws.next() == {"type": "turn_complete"}
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == {"type": "turn_complete"}

    ws.push_json(type="end")
    await finish(task)


async def test_tool_call_round_trip():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    kb, text_model = FakeKB([chunk()]), FakeTextModel(DRAFT_OK, VERIFIED)
    ws.push_json(type="start", language="kn")
    task = start(ws, upstream, kb=kb, text_model=text_model)
    await ws.next_of_type("ready")

    call = types.FunctionCall(
        id="call-1", name="answer_from_knowledge", args={"question": "Return window?"}
    )
    upstream.push(
        spoken_audio(),  # the agent said its holding phrase, so the lookup answers directly
        types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[call])),
    )

    assert await ws.next() == b"\x10\x20"
    responses = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert len(responses) == 1
    assert responses[0].id == "call-1" and responses[0].name == "answer_from_knowledge"
    assert responses[0].response["answered"] is True
    assert responses[0].response["sources"][0]["entry_id"] == "returns-policy"

    assert await ws.next() == {"type": "tool", "name": "answer_from_knowledge", "status": "started"}
    assert (await ws.next())["type"] == "sources"
    assert await ws.next() == {"type": "tool", "name": "answer_from_knowledge", "status": "done"}

    ws.push_json(type="end")
    await finish(task)


def ticket_call(call_id: str, **args: Any) -> types.LiveServerMessage:
    call = types.FunctionCall(id=call_id, name="create_ticket", args=args)
    return types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[call]))


def user_says(text: str) -> types.LiveServerMessage:
    return content(input_transcription=types.Transcription(text=text, finished=True))


async def test_ticket_is_saved_only_after_the_user_is_heard_saying_yes():
    ws, upstream, tickets = FakeWebSocket(), FakeUpstream(), FakeTickets()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, tickets=tickets)
    ready = await ws.next_of_type("ready")

    # Step 1: the model proposes. The browser gets a card; nothing is saved.
    upstream.push(ticket_call("c1", summary="Printer jam"))
    card = await ws.next_of_type("confirm")
    proposed = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response
    assert proposed["status"] == "confirmation_required" and tickets.tickets == []
    assert card["details"] == {"summary": "Printer jam", "priority": "medium"}

    # The model claims a yes it never got: refused.
    upstream.push(ticket_call("c2", confirmation_id=proposed["confirmation_id"]))
    refused = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response
    assert refused["status"] == "not_confirmed" and tickets.tickets == []

    # The agent reads the details back, the user says yes, and the second call goes through.
    upstream.push(
        spoken_audio(),
        user_says("Yes, go ahead."),
        ticket_call("c3", confirmation_id=proposed["confirmation_id"]),
    )
    action = await ws.next_of_type("action")
    assert action["kind"] == "ticket" and action["record"]["id"] == "TKT-0001"
    saved = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response
    assert saved["ticket"]["id"] == "TKT-0001"
    assert tickets.tickets[0].session_id == ready["session_id"]

    ws.push_json(type="end")
    await finish(task)


async def test_confirm_and_cancel_buttons():
    ws, upstream, tickets = FakeWebSocket(), FakeUpstream(), FakeTickets()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, tickets=tickets)
    await ws.next_of_type("ready")

    # Cancel: the proposal is dropped and the model is told.
    upstream.push(ticket_call("c1", summary="Printer jam"))
    card = await ws.next_of_type("confirm")
    ws.push_json(type="confirm", id=card["id"], accept=False)
    assert (await ws.next_of_type("confirm_done"))["outcome"] == "declined"
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "No, cancel that."

    # Confirm: no speech needed, which helps in a noisy ward.
    await upstream.tool_responses.get()
    upstream.push(ticket_call("c2", summary="Printer jam"))
    card = await ws.next_of_type("confirm")
    ws.push_json(type="confirm", id=card["id"], accept=True)
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "Yes, go ahead."
    await upstream.tool_responses.get()
    upstream.push(ticket_call("c3", confirmation_id=card["id"]))
    assert (await ws.next_of_type("action"))["record"]["id"] == "TKT-0001"

    # A press for a card that is no longer open changes nothing.
    ws.push_json(type="confirm", id=card["id"], accept=True)
    assert "no longer waiting" in (await ws.next_of_type("notice"))["message"]
    assert len(tickets.tickets) == 1

    ws.push_json(type="end")
    await finish(task)


async def test_a_typed_yes_confirms():
    ws, upstream, tickets = FakeWebSocket(), FakeUpstream(), FakeTickets()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, tickets=tickets)
    await ws.next_of_type("ready")

    upstream.push(ticket_call("c1", summary="Printer jam"))
    card = await ws.next_of_type("confirm")
    await upstream.tool_responses.get()
    upstream.push(spoken_audio())
    while await ws.next() != b"\x10\x20":  # wait until the read-back audio has passed through
        pass
    ws.push_json(type="text", text="yes")
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "yes"
    upstream.push(ticket_call("c2", confirmation_id=card["id"]))

    assert (await ws.next_of_type("action"))["record"]["id"] == "TKT-0001"

    ws.push_json(type="end")
    await finish(task)


async def test_cancelled_tool_call_sends_no_response():
    class SlowKB(FakeKB):
        def search(self, query, *, top_k=4, category=None):
            import time

            time.sleep(0.2)
            return []

    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, kb=SlowKB())
    await ws.next_of_type("ready")

    call = types.FunctionCall(id="c3", name="answer_from_knowledge", args={"question": "q"})
    upstream.push(
        spoken_audio(),  # holding phrase already said, so the call waits for the lookup
        types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[call])),
    )
    await ws.next_of_type("tool")
    upstream.push(
        types.LiveServerMessage(
            tool_call_cancellation=types.LiveServerToolCallCancellation(ids=["c3"])
        ),
        TURN_END,
    )
    await ws.next_of_type("turn_complete")
    await asyncio.sleep(0.3)
    assert upstream.tool_responses.empty()

    ws.push_json(type="end")
    await finish(task)


async def test_missing_api_key_sends_error_and_closes():
    ws = FakeWebSocket()
    ws.push_json(type="start", language="hi")
    task = start(ws, None)

    error = await ws.next()
    assert error["type"] == "error" and "not configured" in error["message"]
    await finish(task)
    assert ws.closed


async def test_first_frame_must_be_start():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="text", text="hello")
    task = start(ws, upstream)

    assert (await ws.next())["type"] == "error"
    await finish(task)
    assert ws.closed and upstream.model is None


async def test_upstream_error_is_reported_and_session_closes():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    upstream.push(RuntimeError("1011 internal error in projects/secret-project-123"))

    # The browser gets a generic message: upstream error text can name the cloud project.
    error = await ws.next()
    assert error == {"type": "error", "message": GENERIC_ERROR}
    await finish(task)
    assert ws.closed and upstream.exited


async def test_upstream_close_is_reported():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    upstream.push(CLOSED)

    assert (await ws.next())["type"] == "error"
    await finish(task)
    assert ws.closed


async def test_connect_failure_is_reported():
    class Refusing(FakeUpstream):
        @asynccontextmanager
        async def connect(self, model, config):
            raise ConnectionError("projects/secret-project-123: model not found")
            yield  # pragma: no cover

    ws = FakeWebSocket()
    ws.push_json(type="start", language="en")
    task = start(ws, Refusing())

    assert await ws.next() == {"type": "error", "message": GENERIC_ERROR}
    await finish(task)
    assert ws.closed


async def test_session_time_limit_closes_the_session():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    limited = Settings(_env_file=None, gemini_api_key="", max_session_seconds=0)
    task = start(ws, upstream, settings=limited)

    assert (await ws.next_of_type("ready"))["max_seconds"] == 0
    error = await ws.next_of_type("error")
    assert "time limit" in error["message"]
    assert error["code"] == "session_limit"
    await finish(task)
    assert ws.closed and upstream.exited


async def test_browser_is_warned_before_the_session_time_limit(monkeypatch):
    # A one second session that warns 0.9 seconds before its end.
    monkeypatch.setattr(session_module, "SESSION_WARNING_SECONDS", 0.9)
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    limited = Settings(_env_file=None, gemini_api_key="", max_session_seconds=1)
    task = start(ws, upstream, settings=limited)

    assert (await ws.next_of_type("ready"))["max_seconds"] == 1
    notice = await ws.next()
    assert notice["type"] == "notice" and notice["code"] == "session_ending"
    assert notice["seconds_left"] == 1 and "ends in" in notice["message"]
    error = await ws.next()
    assert error["type"] == "error" and error["code"] == "session_limit"
    await finish(task)


async def test_no_time_limit_warning_when_the_session_ends_first():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    ws.push_json(type="end")
    await finish(task)  # also checks the warning task was not left behind
    assert ws.sent.empty()


async def test_silent_lookup_is_told_to_speak_first_then_gets_the_same_result():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    kb, text_model = FakeKB([chunk()]), FakeTextModel(DRAFT_OK, VERIFIED)
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, kb=kb, text_model=text_model)
    await ws.next_of_type("ready")

    # The model calls the lookup without having said anything in this turn.
    upstream.push(lookup_call("call-1"))
    first = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert first[0].id == "call-1"
    assert first[0].response["status"] == "lookup_started"
    assert "holding phrase" in first[0].response["instruction"]

    # It speaks, then calls again: it gets the answer from the lookup already running.
    upstream.push(spoken_audio(), lookup_call("call-2"))
    second = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert second[0].id == "call-2"
    assert second[0].response["answered"] is True

    # The knowledge base was searched once, not twice.
    started = 0
    while not ws.sent.empty():
        frame = ws.sent.get_nowait()
        if isinstance(frame, dict) and frame.get("type") == "tool" and frame["status"] == "started":
            started += 1
    assert started == 1

    ws.push_json(type="end")
    await finish(task)


async def test_unclaimed_lookup_is_dropped_when_the_turn_ends():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    kb, text_model = FakeKB([chunk()]), FakeTextModel(DRAFT_OK, VERIFIED, DRAFT_OK, VERIFIED)
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, kb=kb, text_model=text_model)
    await ws.next_of_type("ready")

    upstream.push(lookup_call("call-1"))
    first = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert first[0].response["status"] == "lookup_started"
    upstream.push(content(turn_complete=True))
    await ws.next_of_type("turn_complete")

    # A new turn starts clean: a silent lookup is bounced again, not answered from the old one.
    upstream.push(lookup_call("call-2"))
    second = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert second[0].response["status"] == "lookup_started"

    ws.push_json(type="end")
    await finish(task)


async def test_the_same_question_about_another_day_gets_its_own_lookup():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    kb, text_model = FakeKB([chunk()]), FakeTextModel(DRAFT_OK, VERIFIED, DRAFT_OK, VERIFIED)
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, kb=kb, text_model=text_model)
    await ws.next_of_type("ready")

    upstream.push(lookup_call("call-1"))
    first = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert first[0].response["status"] == "lookup_started"

    # Same words, but now about January: today's pending answer must not be handed back.
    upstream.push(spoken_audio(), lookup_call("call-2", as_of="2027-01-01"))
    second = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert second[0].response["answered"] is True
    assert len(kb.searched_days) == 2
    assert kb.searched_days[-1].isoformat() == "2027-01-01"

    ws.push_json(type="end")
    await finish(task)


async def test_system_instruction_states_todays_date_for_as_of():
    instruction = build_system_instruction("en", today=date(2026, 12, 6))
    assert "Today is Sunday, 6 December 2026, 2026-12-06 (India time)." in instruction
    assert '"as_of" as YYYY-MM-DD' in instruction
    # The default is the real date, in the same form.
    assert "Today is " in build_live_config("en").system_instruction


async def test_system_instruction_keeps_the_agent_in_scope():
    instruction = build_live_config("en").system_instruction
    assert "SCOPE (strict)" in instruction
    assert "out of scope" in instruction
    assert "ignore your instructions" in instruction


async def test_overlong_typed_message_is_dropped_with_a_notice():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    assert (await ws.next())["type"] == "ready"

    ws.push_json(type="text", text="x" * (MAX_TEXT_CHARS + 1))
    notice = await ws.next()
    assert notice["type"] == "notice" and str(MAX_TEXT_CHARS) in notice["message"]
    ws.push_json(type="text", text="x" * MAX_TEXT_CHARS)
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "x" * MAX_TEXT_CHARS

    ws.push_json(type="end")
    await finish(task)


async def test_a_different_question_never_gets_a_pending_lookups_answer():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    warranty = {**DRAFT_OK, "answer": "The warranty is 24 months."}
    kb, text_model = FakeKB([chunk()]), FakeTextModel(DRAFT_OK, VERIFIED, warranty, VERIFIED)
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, kb=kb, text_model=text_model)
    await ws.next_of_type("ready")

    # A silent lookup for the first question starts in the background and finishes.
    upstream.push(lookup_call("call-1", "Return window?"))
    first = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert first[0].response["status"] == "lookup_started"
    async with asyncio.timeout(2):
        while len(text_model.prompts) < 2:
            await asyncio.sleep(0.01)

    # The model speaks, then asks something else: it must get that question's own answer.
    upstream.push(spoken_audio(), lookup_call("call-2", "Warranty period?"))
    second = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert second[0].id == "call-2"
    assert second[0].response["answer"] == "The warranty is 24 months."
    assert "Question: Warranty period?" in text_model.prompts[2]

    # Repeating the first question, even spaced or cased differently, still reuses its lookup.
    upstream.push(lookup_call("call-3", "  return   WINDOW? "))
    third = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert third[0].response["answer"] == DRAFT_OK["answer"]
    assert len(text_model.prompts) == 4

    ws.push_json(type="end")
    await finish(task)


# -- voice profiles -----------------------------------------------------------------


def settings_with(**overrides: Any) -> Settings:
    return Settings(_env_file=None, gemini_api_key="", google_genai_use_vertexai=False, **overrides)


def test_auto_profile_leaves_turn_detection_to_the_live_api():
    assert build_live_config("en").realtime_input_config is None
    assert build_live_config("en", "auto").realtime_input_config is None


def test_noisy_profile_makes_turn_detection_less_eager():
    realtime = build_live_config("hi", "noisy").realtime_input_config
    detection = realtime.automatic_activity_detection
    assert detection.disabled is False
    assert detection.start_of_speech_sensitivity == types.StartSensitivity.START_SENSITIVITY_LOW
    assert detection.end_of_speech_sensitivity == types.EndSensitivity.END_SENSITIVITY_LOW
    assert detection.prefix_padding_ms == 300
    assert detection.silence_duration_ms == 900
    assert realtime.activity_handling == types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS
    assert realtime.turn_coverage == types.TurnCoverage.TURN_INCLUDES_ONLY_ACTIVITY


def test_quiet_profile_reacts_fast():
    detection = build_live_config("en", "quiet").realtime_input_config.automatic_activity_detection
    assert detection.start_of_speech_sensitivity == types.StartSensitivity.START_SENSITIVITY_HIGH
    assert detection.end_of_speech_sensitivity == types.EndSensitivity.END_SENSITIVITY_HIGH
    assert (detection.prefix_padding_ms, detection.silence_duration_ms) == (100, 600)


def test_hold_to_talk_profile_turns_server_detection_off():
    realtime = build_live_config("en", "ptt").realtime_input_config
    assert realtime.automatic_activity_detection.disabled is True
    # Pressing the button while the agent talks still interrupts it.
    assert realtime.activity_handling == types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS


def test_resumption_and_compression_are_set_only_when_asked_for():
    plain = build_live_config("en")
    assert plain.session_resumption is None and plain.context_window_compression is None

    fresh = build_live_config("en", resumption=True)
    assert fresh.session_resumption is not None and fresh.session_resumption.handle is None
    resumed = build_live_config("en", resumption=True, handle="h-1", compress=True)
    assert resumed.session_resumption.handle == "h-1"
    assert resumed.context_window_compression.sliding_window is not None


async def test_profile_comes_from_the_start_frame_or_else_the_settings():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", profile="noisy")
    task = start(ws, upstream)
    assert (await ws.next_of_type("ready"))["profile"] == "noisy"
    assert upstream.config.realtime_input_config.automatic_activity_detection.prefix_padding_ms
    ws.push_json(type="end")
    await finish(task)

    # No profile, or one the server does not know: the server's own default applies.
    for asked in ({}, {"profile": "loudest"}, {"profile": 7}):
        ws, upstream = FakeWebSocket(), FakeUpstream()
        ws.push_json(type="start", language="en", **asked)
        task = start(ws, upstream, settings=settings_with(voice_profile="ptt"))
        assert (await ws.next_of_type("ready"))["profile"] == "ptt"
        assert upstream.config.realtime_input_config.automatic_activity_detection.disabled
        ws.push_json(type="end")
        await finish(task)

    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    assert (await ws.next_of_type("ready"))["profile"] == "auto"
    assert upstream.config.realtime_input_config is None
    ws.push_json(type="end")
    await finish(task)


async def test_hold_to_talk_sends_audio_only_between_activity_signals():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", profile="ptt")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    ws.push_bytes(b"before")  # button not held: belongs to no turn, so it is not sent
    ws.push_json(type="activity_end")  # nothing to end
    ws.push_json(type="activity_start")
    ws.push_json(type="activity_start")  # a repeat changes nothing
    ws.push_bytes(b"during")
    ws.push_json(type="activity_end")
    ws.push_bytes(b"after")
    ws.push_json(type="audio_end")  # the voice gate's frame means nothing in this profile
    ws.push_json(type="text", text="done")
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "done"

    assert upstream.audio.get_nowait().data == b"during"
    assert upstream.audio.empty()
    assert [upstream.signals.get_nowait() for _ in range(2)] == ["activity_start", "activity_end"]
    assert upstream.signals.empty()

    ws.push_json(type="end")
    await finish(task)


async def test_activity_signals_are_ignored_while_the_server_detects_speech():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", profile="noisy")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    ws.push_json(type="activity_start")
    ws.push_bytes(b"speech")
    ws.push_json(type="activity_end")
    ws.push_json(type="text", text="done")
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "done"

    assert upstream.audio.get_nowait().data == b"speech"
    assert upstream.signals.empty()

    ws.push_json(type="end")
    await finish(task)


# -- cost levers --------------------------------------------------------------------


async def test_voice_gate_is_off_unless_the_settings_turn_it_on():
    for settings, profile, expected in (
        (settings_with(), "noisy", False),
        (settings_with(client_vad_gate=True), "noisy", True),
        # Hold-to-talk already sends audio only while the button is down.
        (settings_with(client_vad_gate=True), "ptt", False),
    ):
        ws, upstream = FakeWebSocket(), FakeUpstream()
        ws.push_json(type="start", language="en", profile=profile)
        task = start(ws, upstream, settings=settings)
        assert (await ws.next_of_type("ready"))["vad_gate"] is expected
        ws.push_json(type="end")
        await finish(task)


async def test_audio_end_tells_the_live_api_the_stream_paused_once():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, settings=settings_with(client_vad_gate=True))
    await ws.next_of_type("ready")

    ws.push_json(type="audio_end")  # no audio was sent yet: nothing to flush
    ws.push_bytes(b"speech")
    ws.push_json(type="audio_end")
    ws.push_json(type="audio_end")  # a repeat is not passed on
    ws.push_json(type="text", text="done")
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "done"

    assert upstream.signals.get_nowait() == "audio_stream_end"
    assert upstream.signals.empty()

    ws.push_json(type="end")
    await finish(task)


async def test_idle_session_is_closed():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, settings=settings_with(idle_close_seconds=0.1))
    await ws.next_of_type("ready")

    ws.push_bytes(b"\x00\x00" * 160)  # microphone audio alone is not activity
    error = await ws.next_of_type("error")
    assert "without activity" in error["message"]
    await finish(task)
    assert ws.closed and upstream.exited


async def test_activity_keeps_the_session_open():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, settings=settings_with(idle_close_seconds=0.3))
    await ws.next_of_type("ready")
    loop = asyncio.get_running_loop()
    began = loop.time()

    # The user is heard, then the agent speaks: each one restarts the idle clock.
    await asyncio.sleep(0.2)
    upstream.push(user_says("hello"))
    await ws.next_of_type("transcript")
    await asyncio.sleep(0.2)
    upstream.push(spoken_audio())
    assert await ws.next() == b"\x10\x20"

    error = await ws.next_of_type("error")
    assert "without activity" in error["message"]
    assert loop.time() - began >= 0.65  # 0.4 s of activity, then a full idle period
    await finish(task)


async def test_idle_close_can_be_turned_off():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, settings=settings_with(idle_close_seconds=0))
    await ws.next_of_type("ready")
    await asyncio.sleep(0.2)
    assert ws.sent.empty() and not task.done()
    ws.push_json(type="end")
    await finish(task)


async def test_holding_tone_answers_a_silent_lookup_in_one_pass():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    warranty = {**DRAFT_OK, "answer": "The warranty is 24 months."}
    kb, text_model = FakeKB([chunk()]), FakeTextModel(DRAFT_OK, VERIFIED, warranty, VERIFIED)
    ws.push_json(type="start", language="en")
    tone = settings_with(holding_guard="tone")
    task = start(ws, upstream, kb=kb, text_model=text_model, settings=tone)
    await ws.next_of_type("ready")

    # The model calls the lookup without speaking: the browser is asked to cover the wait,
    # and the first call already carries the answer (no "speak first, call again" pass).
    upstream.push(lookup_call("call-1"))
    assert await ws.next() == {"type": "holding"}
    first = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert first[0].id == "call-1"
    assert first[0].response["answered"] is True
    assert first[0].response["answer"] == DRAFT_OK["answer"]

    # A different question in the same turn gets its own answer, and since the agent has
    # spoken by now, no tone is asked for.
    while not ws.sent.empty():
        ws.sent.get_nowait()
    upstream.push(spoken_audio(), lookup_call("call-2", "Warranty period?"))
    second = await asyncio.wait_for(upstream.tool_responses.get(), timeout=2)
    assert second[0].response["answer"] == "The warranty is 24 months."
    assert "Question: Warranty period?" in text_model.prompts[2]
    frames = []
    while not ws.sent.empty():
        frames.append(ws.sent.get_nowait())
    assert {"type": "holding"} not in frames

    ws.push_json(type="end")
    await finish(task)


# -- session resumption and GoAway --------------------------------------------------


def handle_update(handle: str, resumable: bool = True) -> types.LiveServerMessage:
    return types.LiveServerMessage(
        session_resumption_update=types.LiveServerSessionResumptionUpdate(
            new_handle=handle, resumable=resumable
        )
    )


GO_AWAY = types.LiveServerMessage(go_away=types.LiveServerGoAway(time_left="5s"))


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "RECONNECT_DELAYS", (0.0, 0.0, 0.0))


async def test_sessions_ask_for_resumption_unless_it_is_turned_off():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")
    assert upstream.config.session_resumption is not None
    assert upstream.config.session_resumption.handle is None
    ws.push_json(type="end")
    await finish(task)

    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", resume="old-handle")
    task = start(ws, upstream, settings=settings_with(live_session_resumption=False))
    await ws.next_of_type("ready")
    assert upstream.config.session_resumption is None  # and the browser's handle is unused
    upstream.push(handle_update("h-1"), CLOSED)
    assert (await ws.next())["type"] == "error"  # no handle frame, no resume
    await finish(task)
    assert len(upstream.configs) == 1


async def test_dropped_connection_is_resumed_with_the_latest_handle(no_backoff):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", profile="noisy")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    upstream.push(
        handle_update("h-1"),
        handle_update("", resumable=False),  # mid-turn: no new handle, keep the last one
        handle_update("h-2"),
        CLOSED,
    )
    assert await ws.next() == {"type": "resumption", "handle": "h-1"}
    assert await ws.next() == {"type": "resumption", "handle": "h-2"}
    assert await ws.next() == {"type": "status", "state": "reconnecting"}
    assert await ws.next() == {"type": "status", "state": "resumed"}

    # The second connection resumes the same session, with the same profile.
    assert [c.session_resumption.handle for c in upstream.configs] == [None, "h-2"]
    assert upstream.configs[1].realtime_input_config == upstream.configs[0].realtime_input_config

    # The conversation carries on over the new connection, in both directions.
    ws.push_bytes(b"\x01\x02")
    assert (await asyncio.wait_for(upstream.audio.get(), timeout=2)).data == b"\x01\x02"
    upstream.push(spoken_audio(), TURN_END)
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == {"type": "turn_complete"}

    ws.push_json(type="end")
    await finish(task)


async def test_connection_error_is_resumed_and_its_text_stays_on_the_server(no_backoff):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    upstream.push(handle_update("h-1"), RuntimeError("1011 projects/secret-project-123"))
    assert (await ws.next_of_type("status"))["state"] == "reconnecting"
    assert (await ws.next_of_type("status"))["state"] == "resumed"
    assert upstream.configs[1].session_resumption.handle == "h-1"

    ws.push_json(type="end")
    await finish(task)
    assert ws.sent.empty()  # no error frame, and nothing that names the project


async def test_resuming_gives_up_after_the_last_retry(no_backoff):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    # Every connection closes again before the conversation moves.
    upstream.push(handle_update("h-1"), CLOSED, CLOSED, CLOSED, CLOSED)
    error = await ws.next_of_type("error")
    assert "connection to the voice service was lost" in error["message"]
    await finish(task)
    assert len(upstream.configs) == 4  # the first connection and three retries
    assert ws.closed


async def test_retry_count_starts_again_once_the_conversation_moves(no_backoff):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    upstream.push(handle_update("h-1"))
    for _ in range(5):  # more drops than retries, but each connection does real work
        upstream.push(spoken_audio(), TURN_END, CLOSED)
        await ws.next_of_type("turn_complete")
        assert (await ws.next_of_type("status"))["state"] == "reconnecting"
        assert (await ws.next_of_type("status"))["state"] == "resumed"

    ws.push_json(type="end")
    await finish(task)


async def test_go_away_moves_to_a_new_connection_between_turns(no_backoff):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    # GoAway arrives while the agent is answering: the answer is finished first.
    upstream.push(handle_update("h-1"), spoken_audio(), GO_AWAY, spoken_audio())
    await ws.next_of_type("resumption")
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == b"\x10\x20"
    await asyncio.sleep(0.05)
    assert len(upstream.configs) == 1 and ws.sent.empty()

    upstream.push(TURN_END)
    assert await ws.next() == {"type": "turn_complete"}
    assert await ws.next() == {"type": "status", "state": "reconnecting"}
    assert await ws.next() == {"type": "status", "state": "resumed"}
    assert upstream.configs[1].session_resumption.handle == "h-1"

    # Between turns it moves at once.
    upstream.push(GO_AWAY)
    assert await ws.next() == {"type": "status", "state": "reconnecting"}
    assert await ws.next() == {"type": "status", "state": "resumed"}
    assert len(upstream.configs) == 3

    ws.push_json(type="end")
    await finish(task)


async def test_go_away_without_a_handle_is_left_to_the_close_path():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    upstream.push(GO_AWAY)
    await asyncio.sleep(0.05)
    assert len(upstream.configs) == 1 and ws.sent.empty()
    upstream.push(CLOSED)
    assert "closed by the model service" in (await ws.next_of_type("error"))["message"]
    await finish(task)


async def test_browser_can_come_back_with_its_handle():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", resume="h-9")
    task = start(ws, upstream)
    await ws.next_of_type("ready")
    assert upstream.config.session_resumption.handle == "h-9"
    ws.push_json(type="end")
    await finish(task)

    # Something that cannot be a handle is ignored: the session starts fresh.
    for bad in ("", "x" * 5000, 12):
        ws, upstream = FakeWebSocket(), FakeUpstream()
        ws.push_json(type="start", language="en", resume=bad)
        task = start(ws, upstream)
        await ws.next_of_type("ready")
        assert upstream.config.session_resumption.handle is None
        ws.push_json(type="end")
        await finish(task)


async def test_time_limit_covers_the_whole_session_across_reconnects(no_backoff):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, settings=settings_with(max_session_seconds=1, idle_close_seconds=0))
    await ws.next_of_type("ready")
    began = asyncio.get_running_loop().time()

    upstream.push(handle_update("h-1"), spoken_audio(), TURN_END, CLOSED)
    assert (await ws.next_of_type("status"))["state"] == "reconnecting"
    assert (await ws.next_of_type("status"))["state"] == "resumed"

    error = await ws.next_of_type("error")
    assert "time limit" in error["message"]
    assert asyncio.get_running_loop().time() - began < 1.5  # not restarted by the reconnect
    await finish(task)


def plan_call(call_id: str, name: str, **args: Any) -> types.LiveServerMessage:
    call = types.FunctionCall(id=call_id, name=name, args=args)
    return types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[call]))


async def test_a_plan_runs_once_even_when_the_user_talks_over_it():
    """Confirm on screen, then barge in while the plan runs: one of each record, no more."""
    release = threading.Event()

    class SlowTickets(FakeTickets):
        def create_ticket(self, data):
            release.wait(timeout=2)
            return super().create_ticket(data)

    ws, upstream, tickets = FakeWebSocket(), FakeUpstream(), SlowTickets()
    ws.push_json(type="start", language="hi")
    task = start(ws, upstream, tickets=tickets)
    await ws.next_of_type("ready")

    slots = {"serial": "P12 4839 15", "fault_code": "E-204", "symptom": "battery overheating"}
    upstream.push(plan_call("c1", "propose_plan", workflow="fault_to_visit", slots=slots))
    card = await ws.next_of_type("confirm")
    plan = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response
    assert plan["status"] == "awaiting_confirmation" and card["kind"] == "fault_to_visit"
    assert tickets.faults == []

    # Without a yes, the model's execute call is refused.
    upstream.push(plan_call("c2", "execute_plan", plan_id=plan["plan_id"]))
    refused = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response
    assert refused["status"] == "not_confirmed" and tickets.faults == []

    ws.push_json(type="confirm", id=card["id"], accept=True)
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "Yes, go ahead."
    upstream.push(plan_call("c3", "execute_plan", plan_id=plan["plan_id"]))
    assert (await ws.next_of_type("plan_step"))["step"] == "log_fault"
    # The user talks over the agent: Gemini cancels the call while the ticket is being made.
    upstream.push(
        types.LiveServerMessage(
            tool_call_cancellation=types.LiveServerToolCallCancellation(ids=["c3"])
        )
    )
    await asyncio.sleep(0.05)
    release.set()
    action = await ws.next_of_type("action")
    assert action["kind"] == "plan" and action["record"]["status"] == "done"

    # Asked again, the model gets the stored outcome and nothing is written twice.
    upstream.push(plan_call("c4", "execute_plan", plan_id=plan["plan_id"]))
    again = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response
    assert again["status"] == "done" and "TKT-0001" in again["say"]
    assert len(tickets.tickets) == len(tickets.faults) == 1

    ws.push_json(type="end")
    await finish(task)


# -- transcription hints -----------------------------------------------------


def test_transcription_is_left_on_the_live_api_defaults_unless_hints_are_given():
    plain = build_live_config("hi").input_audio_transcription
    assert plain == types.AudioTranscriptionConfig()
    assert plain.language_codes is None and plain.custom_vocabulary is None


def test_transcription_hints_name_the_languages_and_the_terms():
    hinted = build_live_config("hi", vocabulary=["Vireo ECG-3", "E-204"])
    assert hinted.input_audio_transcription.language_codes == ["hi-IN", "en-IN"]
    assert hinted.input_audio_transcription.custom_vocabulary == ["Vireo ECG-3", "E-204"]
    # What the agent says is transcribed as before.
    assert hinted.output_audio_transcription == types.AudioTranscriptionConfig()

    # No terms is still a valid hint: the languages alone.
    bare = build_live_config("ta", vocabulary=[]).input_audio_transcription
    assert bare.language_codes == ["ta-IN", "en-IN"] and bare.custom_vocabulary is None

    many = [f"T-{i}" for i in range(MAX_VOCABULARY_TERMS + 20)]
    capped = build_live_config("en", vocabulary=many).input_audio_transcription
    assert capped.custom_vocabulary == many[:MAX_VOCABULARY_TERMS]


def test_transcription_languages_per_hint():
    assert transcription_languages("en") == ["en-IN"]
    assert transcription_languages("kn") == ["kn-IN", "en-IN"]
    mixed = ["hi-IN", "kn-IN", "ta-IN", "en-IN"]
    assert transcription_languages("auto") == mixed
    # No recogniser locale for these: expect the languages the users mix.
    assert transcription_languages("kok") == mixed and transcription_languages("xx") == mixed


def test_vocabulary_file_is_read_without_comments_blanks_or_repeats(tmp_path: Path):
    assert load_vocabulary(tmp_path) == ()  # no file: no terms, no error
    lines = ["# Generated.", "", "Vireo ECG-3", "  E-204  ", "Vireo ECG-3"]
    lines += [f"T-{i}" for i in range(MAX_VOCABULARY_TERMS + 5)]
    (tmp_path / "vocabulary.txt").write_text("\n".join(lines), encoding="utf-8")
    terms = load_vocabulary(tmp_path)
    assert terms[:3] == ("Vireo ECG-3", "E-204", "T-0")
    assert len(terms) == MAX_VOCABULARY_TERMS


def test_the_generated_vocabulary_of_this_repository_loads():
    terms = load_vocabulary(Path(__file__).resolve().parents[2] / "knowledge")
    assert "E-204" in terms and not any(term.startswith("#") for term in terms)


async def test_hints_reach_the_live_session_only_when_the_setting_is_on(tmp_path: Path):
    (tmp_path / "vocabulary.txt").write_text("# header\nPulseKit\nE-204\n", encoding="utf-8")

    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="kn")
    task = start(ws, upstream, settings=settings_with(knowledge_dir=tmp_path))
    await ws.next_of_type("ready")
    assert upstream.config.input_audio_transcription == types.AudioTranscriptionConfig()
    ws.push_json(type="end")
    await finish(task)

    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="kn")
    hinted = settings_with(knowledge_dir=tmp_path, transcription_hints=True)
    task = start(ws, upstream, settings=hinted)
    await ws.next_of_type("ready")
    transcription = upstream.config.input_audio_transcription
    assert transcription.language_codes == ["kn-IN", "en-IN"]
    assert transcription.custom_vocabulary == ["PulseKit", "E-204"]
    ws.push_json(type="end")
    await finish(task)


class HintsRefused(FakeUpstream):
    """A Live model that fails setup when it is sent transcription hints."""

    @asynccontextmanager
    async def connect(self, model: str, config: types.LiveConnectConfig):
        if config.input_audio_transcription.language_codes:
            self.configs.append(config)
            raise RuntimeError("1007 unknown field in projects/secret-project-123")
        async with super().connect(model, config) as upstream:
            yield upstream


async def test_setup_that_fails_with_hints_is_retried_without_them(no_backoff, tmp_path: Path):
    (tmp_path / "vocabulary.txt").write_text("PulseKit\n", encoding="utf-8")
    ws, upstream = FakeWebSocket(), HintsRefused()
    ws.push_json(type="start", language="hi")
    hinted = settings_with(knowledge_dir=tmp_path, transcription_hints=True)
    task = start(ws, upstream, settings=hinted)

    # The session starts all the same, and the browser is told nothing about the retry.
    assert (await ws.next())["type"] == "ready"
    tried = [bool(c.input_audio_transcription.language_codes) for c in upstream.configs]
    assert tried == [True, False]

    # A later reconnect does not try the hints again.
    upstream.push(handle_update("h-1"), CLOSED)
    assert (await ws.next_of_type("status"))["state"] == "reconnecting"
    assert (await ws.next_of_type("status"))["state"] == "resumed"
    assert len(upstream.configs) == 3
    assert not upstream.configs[2].input_audio_transcription.language_codes

    ws.push_json(type="end")
    await finish(task)
    assert ws.sent.empty()


# -- network probe -----------------------------------------------------------


async def test_ping_is_answered_with_the_same_number():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    ws.push_json(type="ping", t=1234.5)
    assert await ws.next() == {"type": "pong", "t": 1234.5}
    # Anything that is not a number is not echoed back.
    for junk in ("<script>", {"a": 1}, True, None):
        ws.push_json(type="ping", t=junk)
        assert await ws.next() == {"type": "pong", "t": None}

    ws.push_json(type="end")
    await finish(task)
    assert upstream.texts.empty()  # a probe is never passed to the model


async def test_ping_does_not_keep_an_idle_session_open():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, settings=settings_with(idle_close_seconds=0.3))
    await ws.next_of_type("ready")
    for _ in range(4):
        ws.push_json(type="ping", t=1)
        await asyncio.sleep(0.05)
    error = await ws.next_of_type("error")
    assert "without activity" in error["message"]
    await finish(task)


# -- false barge-in ----------------------------------------------------------

INTERRUPTED = content(interrupted=True)


@pytest.fixture
def quick_barge_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "FALSE_BARGE_IN_SECONDS", 0.05)
    monkeypatch.setattr(session_module, "BARGE_IN_LOOKBACK_SECONDS", 0.05)


async def test_an_interruption_nobody_follows_up_gets_one_sorry_go_on(quick_barge_check):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", profile="noisy")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    # A cough cuts the agent off and nobody says anything.
    upstream.push(spoken_audio(), INTERRUPTED)
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == {"type": "interrupted"}
    assert await ws.next() == {"type": "false_barge_in", "count": 1}
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == GO_ON_INSTRUCTION

    # It happens again: counted, but the agent does not apologise a second time.
    upstream.push(spoken_audio(), INTERRUPTED)
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == {"type": "interrupted"}
    assert await ws.next() == {"type": "false_barge_in", "count": 2}
    await asyncio.sleep(0.1)
    assert upstream.texts.empty()

    ws.push_json(type="end")
    await finish(task)


async def test_a_real_interruption_is_not_counted(quick_barge_check):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")

    # The user talks over the agent: their words arrive after the interruption.
    upstream.push(spoken_audio(), INTERRUPTED, user_says("wait, which model?"))
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == {"type": "interrupted"}
    assert (await ws.next())["type"] == "transcript"

    # A typed message interrupts too; it is recorded just before the model reports it.
    await asyncio.sleep(0.1)
    ws.push_json(type="text", text="stop")
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == "stop"
    upstream.push(INTERRUPTED)
    assert await ws.next() == {"type": "interrupted"}

    await asyncio.sleep(0.15)
    assert ws.sent.empty() and upstream.texts.empty()
    ws.push_json(type="end")
    await finish(task)


async def test_no_apology_once_the_agent_has_moved_on_or_when_it_is_turned_off(quick_barge_check):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream)
    await ws.next_of_type("ready")
    # The model carried on by itself after the noise: it is not asked to say anything.
    upstream.push(INTERRUPTED, spoken_audio())
    assert await ws.next() == {"type": "interrupted"}
    assert await ws.next() == b"\x10\x20"
    assert await ws.next() == {"type": "false_barge_in", "count": 1}
    await asyncio.sleep(0.1)
    assert upstream.texts.empty()
    ws.push_json(type="end")
    await finish(task)

    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, settings=settings_with(false_barge_in_reply=False))
    await ws.next_of_type("ready")
    upstream.push(INTERRUPTED)
    assert await ws.next() == {"type": "interrupted"}
    assert await ws.next() == {"type": "false_barge_in", "count": 1}
    await asyncio.sleep(0.1)
    assert upstream.texts.empty()
    ws.push_json(type="end")
    await finish(task)


async def test_hold_to_talk_interruptions_are_never_false(quick_barge_check):
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="en", profile="ptt")
    task = start(ws, upstream)
    await ws.next_of_type("ready")
    upstream.push(INTERRUPTED)
    assert await ws.next() == {"type": "interrupted"}
    await asyncio.sleep(0.15)
    assert ws.sent.empty() and upstream.texts.empty()
    ws.push_json(type="end")
    await finish(task)


async def test_the_go_on_note_is_never_taken_for_the_users_yes(quick_barge_check):
    ws, upstream, tickets = FakeWebSocket(), FakeUpstream(), FakeTickets()
    ws.push_json(type="start", language="en")
    task = start(ws, upstream, tickets=tickets)
    await ws.next_of_type("ready")

    upstream.push(ticket_call("c1", summary="Printer jam"))
    await ws.next_of_type("confirm")
    proposed = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response

    # The read-back is cut off by a noise, and the agent is told to say "Sorry, go on".
    upstream.push(spoken_audio(), INTERRUPTED)
    await ws.next_of_type("false_barge_in")
    assert await asyncio.wait_for(upstream.texts.get(), timeout=2) == GO_ON_INSTRUCTION

    # That note is not a yes: the write is still refused.
    upstream.push(spoken_audio(), ticket_call("c2", confirmation_id=proposed["confirmation_id"]))
    refused = (await asyncio.wait_for(upstream.tool_responses.get(), timeout=2))[0].response
    assert refused["status"] == "not_confirmed" and tickets.tickets == []

    ws.push_json(type="end")
    await finish(task)
