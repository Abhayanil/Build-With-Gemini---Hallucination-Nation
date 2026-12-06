"""FastAPI app: the one place the components meet."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, WebSocket
from fastapi.staticfiles import StaticFiles

from voice_agent.config import Settings, get_settings
from voice_agent.kb import build_knowledge_base
from voice_agent.live import GeminiTextModel, run_live_session
from voice_agent.live.answering import verifier_from_settings
from voice_agent.ticketing import build_router, build_ticket_store
from voice_agent.workflows import build_plan_engine, build_workflow_router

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
    tickets = build_ticket_store(settings)
    text_model = GeminiTextModel(settings)
    verifier_model = verifier_from_settings(settings)
    plans = build_plan_engine(settings, tickets)

    app = FastAPI(title="Bolo: Voice Knowledge & Decision Agent")
    app.include_router(build_router(tickets))
    app.include_router(build_workflow_router(plans))

    @app.get("/api/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "gemini_configured": settings.genai_configured,
            "backend": "vertexai" if settings.use_vertexai else "gemini-api",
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
        )

    # Mounted last so /api and /ws take precedence.
    app.mount("/", _FreshStaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


app = create_app()
