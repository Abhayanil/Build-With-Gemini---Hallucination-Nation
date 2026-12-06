"""Measure what the cost levers of docs/unit-economics.md change, without a microphone.

It starts the real app on a spare port, holds short sessions over the browser WebSocket
(/ws/live) against the real Live API, and prints each session's `session_total` usage line.

Scenarios:
  speak    two typed questions with HOLDING_GUARD=speak (the default)
  tone     the same two questions with HOLDING_GUARD=tone
  one      one typed question, nothing else
  silence  30 s of digital silence streamed as microphone audio, then the same one
           question: the difference from `one` is what an open, silent microphone adds
           (what the client voice gate removes)

Usage: uv run python scripts/measure_levers.py [speak tone one silence]

It makes live calls (a few cents). It cannot show whether the voice gate clips quiet
speech: that needs a real microphone.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
PORT = 8791
QUESTIONS = ["What is the warranty on the Pulse-3?", "What does error E21 mean on the Pulse-3?"]
SILENCE_SECONDS = 30
CHUNK = bytes(640)  # 20 ms of 16 kHz PCM16 silence
TURN_TIMEOUT = 60.0

SCENARIOS: dict[str, dict[str, str]] = {
    "speak": {"HOLDING_GUARD": "speak"},
    "tone": {"HOLDING_GUARD": "tone"},
    "one": {},
    "silence": {},
}


def start_server(env: dict[str, str]) -> subprocess.Popen[str]:
    return subprocess.Popen(
        ["uv", "run", "uvicorn", "--app-dir", "src", "voice_agent.app:app", "--port", str(PORT)],
        cwd=ROOT,
        env={**os.environ, **env, "PYTHONUNBUFFERED": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


async def wait_until_up() -> None:
    for _ in range(100):
        try:
            _reader, writer = await asyncio.open_connection("127.0.0.1", PORT)
            writer.close()
            return
        except OSError:
            await asyncio.sleep(0.2)
    raise RuntimeError("the server did not start")


async def until(ws, kind: str, timeout: float = TURN_TIMEOUT) -> None:
    """Read frames until a text frame of type `kind` arrives."""
    async with asyncio.timeout(timeout):
        async for frame in ws:
            if isinstance(frame, str) and json.loads(frame).get("type") == kind:
                return


async def ask(ws, question: str) -> None:
    await ws.send(json.dumps({"type": "text", "text": question}))
    await until(ws, "sources")  # the lookup answered; then the agent speaks it
    await until(ws, "turn_complete")


async def session(questions: list[str], silence_first: float = 0.0) -> None:
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws/live", max_size=None) as ws:
        await ws.send(json.dumps({"type": "start", "language": "en"}))
        await until(ws, "ready")
        started = time.monotonic()
        sent = 0
        while (elapsed := time.monotonic() - started) < silence_first:
            while sent < elapsed * 50:  # 50 chunks a second, at real-time pace
                await ws.send(CHUNK)
                sent += 1
            await asyncio.sleep(0.02)
        for question in questions:
            await ask(ws, question)
        await ws.send(json.dumps({"type": "end"}))


async def run(name: str) -> dict | None:
    server = start_server(SCENARIOS[name])
    try:
        await wait_until_up()
        if name == "silence":
            await session(QUESTIONS[:1], silence_first=SILENCE_SECONDS)
        elif name == "one":
            await session(QUESTIONS[:1])
        else:
            await session(QUESTIONS)
        await asyncio.sleep(2)  # let the server write its session_total line
    finally:
        server.terminate()
        output, _ = server.communicate(timeout=20)
    for line in output.splitlines():
        if '"session_total"' in line:
            return json.loads(line)
    print(output[-2000:], file=sys.stderr)
    return None


async def main(names: list[str]) -> None:
    for name in names:
        total = await run(name)
        print(f"== {name}")
        print(json.dumps(total, indent=1) if total else "no session_total line")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or list(SCENARIOS)))
