"""FastAPI app: the one place the components meet."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from voice_agent.config import Settings, get_settings
from voice_agent.intake import MOUNT_PATH as INTAKE_PATH
from voice_agent.intake import OKF_ROOT, bolo_page, build_intake_app
from voice_agent.intake import PAGE as INTAKE_PAGE
from voice_agent.kb import build_knowledge_base
from voice_agent.kb.gap_issues import build_gap_reporter
from voice_agent.live import GeminiTextModel, run_live_session
from voice_agent.live.answering import DEFAULT_MIN_SCORE, verifier_from_settings
from voice_agent.ticketing import build_router, build_ticket_store
from voice_agent.ticketing.ticket_issues import with_ticket_issues
from voice_agent.workflows import build_plan_engine, build_workflow_router, run_sweeper

WEB_DIR = Path(__file__).resolve().parents[2] / "web"


class _FreshStaticFiles(StaticFiles):
    """Static files the browser must revalidate, so a client edit is never served stale."""

    def file_response(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    kb = build_knowledge_base(settings)
    tickets = with_ticket_issues(build_ticket_store(settings), settings)
    text_model = GeminiTextModel(settings)
    verifier_model = verifier_from_settings(settings)
    plans = build_plan_engine(settings, tickets)
    intake = build_intake_app(settings)
    gap_reporter = build_gap_reporter(settings, min_score=DEFAULT_MIN_SCORE)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # The worker that releases expired part holds and sends queued messages.
        every = settings.ops_sweep_seconds
        sweeper = asyncio.create_task(run_sweeper(plans, every)) if every else None
        yield
        if sweeper is not None:
            sweeper.cancel()

    app = FastAPI(title="Bolo: Voice Knowledge & Decision Agent", lifespan=lifespan)
    app.include_router(build_router(tickets))
    app.include_router(build_workflow_router(plans))

    @app.get("/api/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "gemini_configured": settings.genai_configured,
            "backend": "vertexai" if settings.use_vertexai else "gemini-api",
            # True when the knowledge upload page is served at /intake/.
            "intake": intake is not None,
        }

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        # run_live_session accepts and closes the socket itself.
        await run_live_session(
            websocket,
            settings=settings,
            kb=kb,
            tickets=tickets,
            text_model=text_model,
            verifier_model=verifier_model,
            plans=plans,
            gap_reporter=gap_reporter,
        )

    if intake is not None:
        # The Knowledge page: okf-poc's page in Bolo's shell. Declared before the mount, so
        # this answers /intake/ and the mounted app answers everything under it (its API).
        @app.get(f"{INTAKE_PATH}/", include_in_schema=False)
        def intake_page() -> HTMLResponse:
            page = (OKF_ROOT / INTAKE_PAGE).read_text(encoding="utf-8")
            return HTMLResponse(bolo_page(page), headers={"Cache-Control": "no-cache"})

        app.mount(INTAKE_PATH, intake, name="intake")

        @app.get(INTAKE_PATH, include_in_schema=False)
        def intake_without_slash() -> RedirectResponse:
            # The page's addresses are relative, so it must be opened with the slash.
            return RedirectResponse(f"{INTAKE_PATH}/")

    # Mounted last so /api, /ws and /intake take precedence.
    app.mount("/", _FreshStaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


app = create_app()
