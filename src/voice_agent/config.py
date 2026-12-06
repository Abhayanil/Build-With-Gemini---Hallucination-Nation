"""Runtime settings, read from the environment and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Option A (recommended, uses Google Cloud credits): Vertex AI.
    # Auth comes from Application Default Credentials, not a key.
    google_genai_use_vertexai: bool = False
    google_cloud_project: str = ""
    google_cloud_location: str = "us-central1"
    # Vertex AI serves models in different places, so the text, embedding and Live models
    # can use their own region. asia-south1 (Mumbai) is the nearest endpoint to users in
    # India. Empty means "use google_cloud_location".
    text_location: str = "asia-south1"
    embedding_location: str = "asia-south1"
    live_location: str = ""

    # Option B: Gemini Developer API key (AI Studio).
    gemini_api_key: str = ""

    # Empty means "use the default chosen in the component that owns the model".
    live_model: str = ""
    text_model: str = ""
    embedding_model: str = ""
    # Asked when the text model does not answer in time. Empty means "use the default
    # chosen in live/answering.py" (on Vertex AI a lighter Flash model; otherwise none).
    text_fallback_model: str = ""

    # Cheaper model for the verifier pass of the answer pipeline (the draft keeps text_model).
    # Empty means the default in live/answering.py: a lighter Flash model on Vertex AI, the
    # text model otherwise. The verifier still has to pass every answer.
    verifier_model: str = ""
    # Refuse a draft answer, without asking the verifier model, when it states a number that
    # is in none of the passages it cites. It can only refuse more, never accept more.
    verifier_number_check: bool = False

    # Cost guard: a voice session is closed after this many seconds.
    max_session_seconds: int = 180
    # Cost guard: a session with no speech, typing or agent activity for this many seconds
    # is closed. 0 turns it off.
    idle_close_seconds: float = Field(default=60, ge=0)
    # The browser stops sending microphone audio while nobody speaks (a client-side voice
    # gate), so silence is not streamed to the Live API. Off by default: it needs a check
    # with real microphones before it is trusted not to clip quiet speech.
    client_vad_gate: bool = False
    # What covers the wait when the model starts a knowledge lookup without speaking first.
    # "speak": it is told to say a holding phrase and call again (one more model pass).
    # "tone": the lookup is answered on the first call and the browser plays a short tone.
    holding_guard: Literal["speak", "tone"] = "speak"

    # Turn detection when the browser does not choose a profile: "auto" (the Live API's
    # defaults), "quiet", "noisy" (clinics, workshops, roadsides) or "ptt" (hold-to-talk).
    voice_profile: Literal["auto", "quiet", "noisy", "ptt"] = "auto"
    # Ask the Live API for resumption handles, and resume after a GoAway or a dropped
    # connection instead of ending the session.
    live_session_resumption: bool = True
    # Give the Live API's speech recogniser the session's languages and the product names
    # and codes in knowledge/vocabulary.txt. Off until one live session has shown that the
    # model in use accepts them; a session whose setup fails with them carries on without.
    transcription_hints: bool = False
    # After the agent was cut off and nobody turned out to be speaking (a cough, a door),
    # ask it once per session to say "Sorry, go on". The count is reported either way.
    false_barge_in_reply: bool = True

    # Where tickets, device faults, unanswered questions and tips are kept.
    # "local": SQLite and files under data_dir and knowledge_dir (development).
    # "firestore": Firestore in google_cloud_project (hosting, where local disk is wiped).
    storage_backend: Literal["local", "firestore"] = "local"
    firestore_database: str = "(default)"

    knowledge_dir: Path = Path("knowledge")
    data_dir: Path = Path("data")

    # Workflows. There is no sign-in yet, so every session acts as one demo requester in
    # this role. It decides which plans need a supervisor's approval; it is not access control.
    demo_actor_role: Literal["field_engineer", "support_agent", "dispatcher", "supervisor"] = (
        "field_engineer"
    )
    # Seconds between passes of the worker that releases part holds that have run out and
    # sends queued messages. 0 turns it off.
    ops_sweep_seconds: float = Field(default=60, ge=0)

    # Knowledge intake (/intake) opens its pull requests with these. The token needs
    # Contents and Pull requests write on the repository. Empty: drafts can be checked on
    # the page, but no pull request can be opened.
    github_token: str = ""
    github_repo: str = ""
    github_base: str = "main"
    # Questions Bolo could not answer open a "Content missing:" issue on github_repo
    # (voice_agent/kb/gap_issues.py) when the question names a product or fault code.
    # Needs a token with Issues write; without github_token/github_repo they are only logged.
    gap_issues: bool = True
    gap_issues_per_day: int = Field(default=20, ge=0)
    # Each new ticket opens a "Support ticket created:" issue on github_repo, labelled
    # support-ticket and its priority; notes become comments and a cancel closes it
    # (voice_agent/ticketing/ticket_issues.py). Without github_token/github_repo it is off.
    ticket_issues: bool = True
    ticket_issues_per_day: int = Field(default=20, ge=0)

    host: str = "127.0.0.1"
    port: int = 8000

    @property
    def use_vertexai(self) -> bool:
        return self.google_genai_use_vertexai and bool(self.google_cloud_project)

    @property
    def genai_configured(self) -> bool:
        """True when a Gemini client can be created (Vertex AI or API key)."""
        return self.use_vertexai or bool(self.gemini_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
