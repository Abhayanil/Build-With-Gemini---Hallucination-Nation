"""The one place a Gemini client is created.

Vertex AI (billed to the Google Cloud project, so hackathon credits apply) is
used when configured; otherwise the Gemini Developer API key.
"""

from __future__ import annotations

from google import genai

from voice_agent.config import Settings


def make_client(settings: Settings, *, location: str | None = None) -> genai.Client:
    """`location` overrides the Vertex AI region; models are not all served everywhere."""
    if settings.use_vertexai:
        return genai.Client(
            vertexai=True,
            project=settings.google_cloud_project,
            location=location or settings.google_cloud_location,
        )
    if settings.gemini_api_key:
        return genai.Client(api_key=settings.gemini_api_key)
    raise RuntimeError(
        "Gemini is not configured. Set GOOGLE_GENAI_USE_VERTEXAI=true and "
        "GOOGLE_CLOUD_PROJECT (Vertex AI), or GEMINI_API_KEY."
    )
