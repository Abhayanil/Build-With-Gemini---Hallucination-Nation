"""Knowledge intake inside the app: the okf-poc upload page and its API, served at /intake.

A teammate uploads a document there; Gemini drafts OKF entries, the bookkeeper checks them
against `okf-poc/kb`, and the page opens a pull request. Once that is approved and merged,
`scripts/sync_okf.py` carries the entries into `knowledge/` and the agent can speak them.

The intake code stays in `okf-poc/` (its own project and tests). This module only makes it
importable, hands it the app's settings and returns its FastAPI app for mounting. Where
`okf-poc/` is absent (the Cloud Run image leaves it out), the app runs without intake.

The page is okf-poc's own file, shown in Bolo's shell: `bolo_page` adds the app's header
(brand, the Talk / Knowledge switch, the theme button) and `web/intake.css`, which gives it
Bolo's colours and type. Nothing is copied, so a change to the okf-poc page shows up here.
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
PAGE = Path("okf_tools") / "web" / "index.html"

# Addresses are relative to /intake/, so "../" is the voice page and its files.
_HEAD = """\
<meta name="color-scheme" content="light dark">
<link rel="icon" href="data:,">
<link rel="stylesheet" href="../intake.css">
<script>
  // The theme chosen on the Talk page, applied before first paint.
  document.documentElement.dataset.theme = "light";
  try {
    if (localStorage.getItem("voice-agent.theme") === "dark") document.documentElement.dataset.theme = "dark";
  } catch (_) {}
</script>
"""
_HEADER = """\
<header class="bolo-top">
  <a class="brand" href="../" aria-label="Bolo, the Talk page">
    <svg class="mark" viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="9" />
      <path d="M5 17h6l2.5-6 4 12 3-9 1.5 3H27" />
    </svg>
    <span>Bolo</span>
  </a>
  <nav class="pages" aria-label="Pages">
    <a href="../">Talk</a>
    <a href="./" aria-current="page">Knowledge</a>
  </nav>
  <button id="bolo-theme" class="icon-btn" type="button" aria-label="Switch between light and dark">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /></svg>
  </button>
</header>
<script>
  document.getElementById("bolo-theme").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("voice-agent.theme", next); } catch (_) {}
  });
</script>
"""


def bolo_page(html: str) -> str:
    """The okf-poc intake page inside Bolo's shell: its header, colours and type.

    A page without the expected `</head>` and `<body>` is returned as it is.
    """
    if html.count("</head>") != 1 or html.count("<body>") != 1:
        logger.warning("The intake page has no plain </head> and <body>; shown without Bolo's shell.")
        return html
    return html.replace("</head>", _HEAD + "</head>").replace("<body>", "<body>\n" + _HEADER)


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
