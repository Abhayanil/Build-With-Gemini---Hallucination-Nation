"""Knowledge intake inside the app: the okf-poc upload page and its API, served at /intake.

A teammate uploads a document there; Gemini drafts OKF entries, the bookkeeper checks them
against `okf-poc/kb`, and the page opens a pull request. Once that is approved and merged,
`scripts/sync_okf.py` carries the entries into `knowledge/` and the agent can speak them.

The intake code stays in `okf-poc/` (its own project and tests). This module only makes it
importable, hands it the app's settings and returns its FastAPI app for mounting. Where
`okf-poc/` is absent (the Cloud Run image leaves it out), the app runs without intake.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from starlette.types import ASGIApp

from voice_agent.config import Settings

logger = logging.getLogger(__name__)

OKF_ROOT = Path(__file__).resolve().parents[2] / "okf-poc"
MOUNT_PATH = "/intake"


def _share_settings(settings: Settings) -> None:
    """Give the intake code the app's Gemini and GitHub settings.

    It reads plain environment variables, and the app's `.env` is read by pydantic without
    being exported. A variable that is already set in the environment is left alone.
    """
    values = {
        "GOOGLE_GENAI_USE_VERTEXAI": "true" if settings.use_vertexai else "",
        "GOOGLE_CLOUD_PROJECT": settings.google_cloud_project,
        "GEMINI_API_KEY": settings.gemini_api_key,
        "TEXT_LOCATION": settings.text_location,
        "GITHUB_TOKEN": settings.github_token,
        "GITHUB_REPO": settings.github_repo,
        "GITHUB_BASE": settings.github_base,
    }
    for name, value in values.items():
        if value:
            os.environ.setdefault(name, value)


def build_intake_app(settings: Settings, *, okf_root: Path = OKF_ROOT) -> ASGIApp | None:
    """The intake FastAPI app, or None when it cannot run here (the reason is logged)."""
    if not (okf_root / "okf_tools" / "server.py").is_file():
        logger.info("Knowledge intake is off: %s is not in this install.", okf_root)
        return None
    _share_settings(settings)
    if str(okf_root) not in sys.path:
        sys.path.insert(0, str(okf_root))
    try:
        from okf_tools.server import app as intake_app
    except ImportError as error:  # a missing dependency must not stop the voice agent
        logger.warning("Knowledge intake is off: %s: %s", type(error).__name__, error)
        return None
    return intake_app
