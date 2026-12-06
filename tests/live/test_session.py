from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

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
    MAX_TEXT_CHARS,
    build_live_config,
    default_live_model,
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
        self.model: str | None = None
        self.config: types.LiveConnectConfig | None = None
        self.exited = False

    @asynccontextmanager
    async def connect(self, model: str, config: types.LiveConnectConfig):
        self.model, self.config = model, config
        try:
            yield self
        finally:
            self.exited = True

    def push(self, *messages: Any) -> None:
        for message in messages:
            self.outbox.put_nowait(message)

    async def send_realtime_input(
        self, *, audio: types.Blob | None = None, text: str | None = None
    ) -> None:
        if audio is not None:
            self.audio.put_nowait(audio)
        if text is not None:
            self.texts.put_nowait(text)

    async def send_tool_response(self, *, function_responses: list[types.FunctionResponse]) -> None:
        self.tool_responses.put_nowait(function_responses)

    async def receive(self) -> AsyncIterator[types.LiveServerMessage]:
        while True:
            message = await self.outbox.get()
            if message is CLOSED:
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


async def test_auto_language_leaves_speech_locale_unset():
    ws, upstream = FakeWebSocket(), FakeUpstream()
    ws.push_json(type="start", language="auto")
    task = start(ws, upstream)
    await ws.next_of_type("ready")
    assert upstream.config.speech_config is None
    ws.disconnect()
    await finish(task)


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
