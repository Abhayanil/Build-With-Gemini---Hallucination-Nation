"""Usage accounting: counts only, summed per session, and never any user content."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import DRAFT_OK, VERIFIED, FakeKB, FakeTickets, chunk
from google.genai import types

from voice_agent.config import Settings
from voice_agent.live import GeminiTextModel, run_live_session, usage

QUESTION = "What is the return window for the Vireo ECG-3?"
PROJECT = "secret-project-123"


@pytest.fixture(autouse=True)
def _no_session_left_over():
    usage.end_session()
    yield
    usage.end_session()


def lines(caplog: pytest.LogCaptureFixture, kind: str | None = None) -> list[dict[str, Any]]:
    found = [json.loads(r.getMessage()) for r in caplog.records if r.name == "voice_agent.usage"]
    return [line for line in found if kind is None or line["kind"] == kind]


def text_usage(
    prompt: int, output: int, **extra: int
) -> types.GenerateContentResponseUsageMetadata:
    return types.GenerateContentResponseUsageMetadata(
        prompt_token_count=prompt,
        candidates_token_count=output,
        total_token_count=prompt + output,
        **extra,
    )


def live_usage(prompt: int, response: int) -> types.LiveServerMessage:
    return types.LiveServerMessage(
        usage_metadata=types.UsageMetadata(
            prompt_token_count=prompt,
            response_token_count=response,
            total_token_count=prompt + response,
            prompt_tokens_details=[
                types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=prompt),
            ],
            response_tokens_details=[
                types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=response),
                types.ModalityTokenCount(modality=None, token_count=None),
            ],
        )
    )


def audio_out(byte_count: int) -> types.LiveServerMessage:
    part = types.Part(inline_data=types.Blob(data=b"\0" * byte_count, mime_type="audio/pcm"))
    return types.LiveServerMessage(
        server_content=types.LiveServerContent(model_turn=types.Content(parts=[part]))
    )


def test_text_call_is_logged_and_added_to_the_session(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="voice_agent.usage")
    usage.start_session("s1", live_model="live-model")

    usage.record_text_call("flash", text_usage(1000, 80, thoughts_token_count=5))
    usage.record_text_call("flash", text_usage(600, 30))
    usage.end_session()

    first, second = lines(caplog, "text_call")
    assert first == {
        "severity": "INFO",
        "event": "usage",
        "kind": "text_call",
        "session_id": "s1",
        "model": "flash",
        "reported": True,
        "prompt_tokens": 1000,
        "output_tokens": 80,
        "thoughts_tokens": 5,
        "cached_tokens": 0,
        "total_tokens": 1080,
    }
    assert second["prompt_tokens"] == 600
    (total,) = lines(caplog, "session_total")
    assert total["session_id"] == "s1" and total["live_model"] == "live-model"
    assert total["text_calls"] == 2
    assert total["text"] == {
        "prompt_tokens": 1600,
        "output_tokens": 110,
        "thoughts_tokens": 5,
        "cached_tokens": 0,
        "total_tokens": 1710,
    }


def test_missing_usage_metadata_counts_as_zero(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="voice_agent.usage")
    usage.start_session("s1")

    usage.record_text_call("flash", None)
    usage.record_text_call("flash", types.GenerateContentResponseUsageMetadata())
    usage.record_live_message(types.LiveServerMessage(usage_metadata=types.UsageMetadata()))
    usage.record_live_message(types.LiveServerMessage())  # no usage: no line
    usage.record_live_message(object())  # not even a message
    usage.end_session()

    unreported, empty = lines(caplog, "text_call")
    assert unreported["reported"] is False and unreported["total_tokens"] == 0
    assert empty["reported"] is True and empty["prompt_tokens"] == 0
    (live,) = lines(caplog, "live_message")
    assert live["total_tokens"] == 0 and live["prompt_tokens_by_modality"] == {}
    (total,) = lines(caplog, "session_total")
    assert total["text_calls"] == 2 and total["live_usage_messages"] == 1


def test_live_usage_and_audio_seconds_are_summed(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="voice_agent.usage")
    usage.start_session("s1")

    usage.record_audio_in(usage.INPUT_BYTES_PER_SECOND * 3)
    usage.record_live_message(audio_out(usage.OUTPUT_BYTES_PER_SECOND * 2))
    usage.record_live_message(live_usage(100, 50))
    usage.record_live_message(live_usage(300, 70))
    usage.record_lookup()
    usage.end_session()

    first, _ = lines(caplog, "live_message")
    assert first["prompt_tokens"] == 100 and first["response_tokens"] == 50
    assert first["prompt_tokens_by_modality"] == {"AUDIO": 100}
    assert first["response_tokens_by_modality"] == {"AUDIO": 50, "MODALITY_UNSPECIFIED": 0}
    (total,) = lines(caplog, "session_total")
    assert total["audio_in_seconds"] == 3.0 and total["audio_out_seconds"] == 2.0
    assert total["lookups"] == 1
    assert total["live_usage_messages"] == 2
    assert total["live"]["prompt_tokens"] == 400 and total["live"]["response_tokens"] == 120
    assert total["live"]["total_tokens"] == 520
    assert total["live"]["prompt_tokens_by_modality"] == {"AUDIO": 400}
    assert total["live_last_total_tokens"] == 370
    assert total["duration_seconds"] >= 0


def test_calls_outside_a_session_are_logged_without_one(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="voice_agent.usage")

    usage.record_text_call("flash", text_usage(10, 2))  # scripts/run_eval.py, say
    usage.record_audio_in(100)
    usage.record_lookup()
    usage.end_session()

    (line,) = lines(caplog)
    assert line["kind"] == "text_call" and line["session_id"] is None


async def test_tasks_started_by_the_session_add_to_it_and_sessions_stay_apart(
    caplog: pytest.LogCaptureFixture,
):
    caplog.set_level(logging.INFO, logger="voice_agent.usage")

    async def session(name: str, tokens: int) -> None:
        usage.start_session(name)
        await asyncio.sleep(0)
        # A tool call runs as its own task, as in the bridge.
        await asyncio.create_task(asyncio.to_thread(usage.record_lookup))
        await asyncio.create_task(_text_call(tokens))
        usage.end_session()

    async def _text_call(tokens: int) -> None:
        usage.record_text_call("flash", text_usage(tokens, 0))

    await asyncio.gather(
        asyncio.create_task(session("a", 10)), asyncio.create_task(session("b", 20))
    )

    totals = {line["session_id"]: line for line in lines(caplog, "session_total")}
    assert totals["a"]["text"]["prompt_tokens"] == 10 and totals["a"]["lookups"] == 1
    assert totals["b"]["text"]["prompt_tokens"] == 20 and totals["b"]["lookups"] == 1


def test_recording_never_raises(caplog: pytest.LogCaptureFixture, monkeypatch):
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("logging is down")

    monkeypatch.setattr(usage, "_emit", broken)
    usage.start_session("s1")
    usage.record_text_call("flash", text_usage(1, 1))
    usage.record_live_message(live_usage(1, 1))
    usage.end_session()


# -- through the real hooks ----------------------------------------------------------


class _Models:
    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = replies

    async def generate_content(self, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            text=json.dumps(self.replies.pop(0)), usage_metadata=text_usage(900, 40)
        )


def fake_client(*replies: dict[str, Any]) -> Any:
    return SimpleNamespace(aio=SimpleNamespace(models=_Models(list(replies))))


class _Socket:
    def __init__(self) -> None:
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sent: list[Any] = []

    def push(self, **frame: Any) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": json.dumps(frame)})

    async def accept(self) -> None: ...

    async def receive(self) -> dict[str, Any]:
        return await self.inbox.get()

    async def send_text(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)

    async def close(self, code: int = 1000) -> None: ...


class _Upstream:
    def __init__(self) -> None:
        self.outbox: asyncio.Queue[types.LiveServerMessage] = asyncio.Queue()
        self.answered = asyncio.Event()

    @asynccontextmanager
    async def connect(self, model: str, config: types.LiveConnectConfig):
        yield self

    async def send_realtime_input(self, **_kwargs: Any) -> None: ...

    async def send_tool_response(self, *, function_responses: list[Any]) -> None:
        self.answered.set()

    async def receive(self):
        while True:
            yield await self.outbox.get()


async def test_a_voice_session_logs_its_calls_and_one_total_without_user_content(
    caplog: pytest.LogCaptureFixture,
):
    caplog.set_level(logging.INFO, logger="voice_agent.usage")
    settings = Settings(
        _env_file=None,
        gemini_api_key="",
        google_genai_use_vertexai=True,
        google_cloud_project=PROJECT,
    )
    text_model = GeminiTextModel(settings, client=fake_client(DRAFT_OK, VERIFIED))
    ws, upstream = _Socket(), _Upstream()
    ws.push(type="start", language="en")
    task = asyncio.create_task(
        run_live_session(
            ws,
            settings=settings,
            kb=FakeKB([chunk()]),
            tickets=FakeTickets(),
            text_model=text_model,
            connect=upstream.connect,
        )
    )
    # Audio counts only once it can reach the model, so wait for the session to be live.
    while not any(isinstance(f, dict) and f.get("type") == "ready" for f in ws.sent):
        await asyncio.sleep(0.01)
    ws.inbox.put_nowait({"type": "websocket.receive", "bytes": b"\0" * 32_000})
    call = types.FunctionCall(id="c1", name="answer_from_knowledge", args={"question": QUESTION})
    upstream.outbox.put_nowait(audio_out(48_000))  # the holding phrase
    upstream.outbox.put_nowait(
        types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[call]))
    )
    await asyncio.wait_for(upstream.answered.wait(), timeout=2)
    upstream.outbox.put_nowait(live_usage(700, 200))
    while not lines(caplog, "live_message"):
        await asyncio.sleep(0.01)
    ws.push(type="end")
    await asyncio.wait_for(task, timeout=2)

    session_id = next(f["session_id"] for f in ws.sent if isinstance(f, dict))
    text_calls = lines(caplog, "text_call")
    assert [c["prompt_tokens"] for c in text_calls] == [900, 900]  # draft, then verify
    assert {c["session_id"] for c in text_calls} == {session_id}
    (total,) = lines(caplog, "session_total")
    assert total["session_id"] == session_id
    assert total["lookups"] == 1 and total["text_calls"] == 2
    assert total["text"]["total_tokens"] == 1880
    assert total["audio_in_seconds"] == 1.0 and total["audio_out_seconds"] == 1.0
    assert total["live"]["total_tokens"] == 900

    logged = "\n".join(r.getMessage() for r in caplog.records if r.name == "voice_agent.usage")
    assert QUESTION not in logged and "Vireo" not in logged
    assert DRAFT_OK["answer"] not in logged
    assert PROJECT not in logged
    # Nothing about usage goes to the browser.
    assert not any(isinstance(f, dict) and "usage" in json.dumps(f) for f in ws.sent)


async def test_a_session_that_fails_still_logs_its_total(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="voice_agent.usage")

    @asynccontextmanager
    async def failing_connect(model: str, config: types.LiveConnectConfig):
        raise RuntimeError(f"permission denied on project {PROJECT}")
        yield

    ws = _Socket()
    ws.push(type="start", language="en")
    await run_live_session(
        ws,
        settings=Settings(_env_file=None, gemini_api_key="", google_genai_use_vertexai=False),
        kb=FakeKB(),
        tickets=FakeTickets(),
        text_model=GeminiTextModel(Settings(_env_file=None), client=fake_client()),
        connect=failing_connect,
    )

    (total,) = lines(caplog, "session_total")
    assert total["text_calls"] == 0 and total["live_usage_messages"] == 0
    assert PROJECT not in json.dumps(lines(caplog))


def test_lines_go_to_stdout_as_json_when_logging_is_not_configured(capfd, monkeypatch):
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    usage.record_text_call("flash", text_usage(7, 3))

    line = json.loads(capfd.readouterr().out.strip())
    assert line["kind"] == "text_call" and line["total_tokens"] == 10
