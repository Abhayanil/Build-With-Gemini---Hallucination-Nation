"""Gemini call used by the structurer. Same env vars as the voice agent:
GEMINI_API_KEY, or GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT (+ GOOGLE_CLOUD_LOCATION).
Model: STRUCTURER_MODEL (default gemini-2.5-flash).
"""
from __future__ import annotations

import os
from typing import Protocol


class LLM(Protocol):
    def __call__(self, system: str, prompt: str, document: bytes, mime: str) -> str: ...


def configured() -> bool:
    vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() == "true"
    return bool(os.getenv("GEMINI_API_KEY") or (vertex and os.getenv("GOOGLE_CLOUD_PROJECT")))


def gemini() -> LLM:
    from google import genai
    from google.genai import types

    if os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() == "true":
        client = genai.Client(vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"],
                              location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"))
    else:
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    model = os.getenv("STRUCTURER_MODEL", "gemini-2.5-flash")

    def call(system: str, prompt: str, document: bytes, mime: str) -> str:
        if mime == "application/pdf":
            parts = [types.Part.from_text(text=prompt + "\n<document>"),
                     types.Part.from_bytes(data=document, mime_type=mime),
                     types.Part.from_text(text="</document>")]
        else:
            text = document.decode("utf-8", errors="replace")
            parts = [types.Part.from_text(text=f"{prompt}\n<document>\n{text}\n</document>")]
        resp = client.models.generate_content(
            model=model, contents=[types.Content(role="user", parts=parts)],
            config=types.GenerateContentConfig(system_instruction=system, temperature=0,
                                               response_mime_type="application/json"))
        return resp.text or ""

    return call
