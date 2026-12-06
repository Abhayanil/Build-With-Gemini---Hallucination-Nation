"""Gemini call used by the structurer. Same env vars as the voice agent:
GEMINI_API_KEY, or GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT.

  STRUCTURER_MODEL            default gemini-3.5-flash
  STRUCTURER_LOCATION         Vertex AI region; falls back to TEXT_LOCATION, then asia-south1.
                              GOOGLE_CLOUD_LOCATION is not used: the voice agent keeps the Live
                              model's region there, and the text model is served nearer in Mumbai.
  STRUCTURER_THINKING_BUDGET  thinking tokens per call; default 0 (off). -1 lets the model decide.
  STRUCTURER_RESPONSE_SCHEMA  "off" sends no output schema (JSON mode only).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Protocol

from okf.schema import EntryType, Provenance, RelationKind

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-3.5-flash"
DEFAULT_LOCATION = "asia-south1"
DEFAULT_THINKING_BUDGET = 0

_DATE = {"type": "string", "description": "YYYY-MM-DD"}
_ID = "lowercase letters and digits joined by single hyphens"
# What the model may return: {"entries": [...]}. Plain JSON Schema, limited to the keywords
# Gemini documents for response_json_schema. status, approved_by, version and source are
# absent on purpose: code sets them. Optional fields are left out rather than null.
ENTRIES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"entries": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": _ID},
            "type": {"type": "string", "enum": [t.value for t in EntryType]},
            "title": {"type": "string"},
            "entity": {"type": "string", "description": _ID},
            "effective_from": _DATE,
            "effective_to": _DATE,
            "owner": {"type": "string"},
            "section": {"type": "string"},
            "relations": {"type": "array", "items": {
                "type": "object",
                "properties": {"kind": {"type": "string", "enum": [k.value for k in RelationKind]},
                               "target": {"type": "string"}},
                "required": ["kind", "target"]}},
            "facts": {"type": "array", "items": {
                "type": "object",
                "properties": {"key": {"type": "string"},
                               "value": {"anyOf": [{"type": "number"}, {"type": "boolean"}, {"type": "string"}]},
                               "unit": {"type": "string"},
                               "provenance": {"type": "string", "enum": [p.value for p in Provenance]}},
                "required": ["key", "value", "provenance"]}},
            "body": {"type": "string"},
        },
        "required": ["id", "type", "title", "entity", "effective_from", "owner", "facts", "body"]}}},
    "required": ["entries"],
}


class LLM(Protocol):
    def __call__(self, system: str, prompt: str, document: bytes, mime: str) -> str: ...


def configured() -> bool:
    vertex = _env("GOOGLE_GENAI_USE_VERTEXAI").lower() == "true"
    return bool(_env("GEMINI_API_KEY") or (vertex and _env("GOOGLE_CLOUD_PROJECT")))


def _env(name: str) -> str:
    """An env value with spaces and one pair of surrounding quotes removed ("" when unset)."""
    v = os.getenv(name, "").strip()
    return v[1:-1].strip() if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v


def model_name() -> str:
    return _env("STRUCTURER_MODEL") or DEFAULT_MODEL


def location() -> str:
    return _env("STRUCTURER_LOCATION") or _env("TEXT_LOCATION") or DEFAULT_LOCATION


def thinking_budget() -> int:
    raw = _env("STRUCTURER_THINKING_BUDGET")
    try:
        return int(raw) if raw else DEFAULT_THINKING_BUDGET
    except ValueError:
        logger.warning("STRUCTURER_THINKING_BUDGET=%r is not a whole number; using %d", raw, DEFAULT_THINKING_BUDGET)
        return DEFAULT_THINKING_BUDGET


def generation_config(system: str, *, schema: bool = True) -> dict[str, Any]:
    """Keyword arguments for google.genai types.GenerateContentConfig."""
    cfg: dict[str, Any] = {"system_instruction": system, "temperature": 0,
                           "response_mime_type": "application/json",
                           "thinking_config": {"thinking_budget": thinking_budget()}}
    if schema and _env("STRUCTURER_RESPONSE_SCHEMA").lower() not in ("off", "false", "0", "no"):
        cfg["response_json_schema"] = ENTRIES_SCHEMA
    return cfg


def gemini() -> LLM:
    from google import genai
    from google.genai import types

    if _env("GOOGLE_GENAI_USE_VERTEXAI").lower() == "true":
        client = genai.Client(vertexai=True, project=_env("GOOGLE_CLOUD_PROJECT"), location=location())
    else:
        client = genai.Client(api_key=_env("GEMINI_API_KEY"))
    model = model_name()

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
            config=types.GenerateContentConfig(**generation_config(system)))
        return resp.text or ""

    return call
