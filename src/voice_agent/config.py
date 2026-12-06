"""Runtime settings, read from the environment and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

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

    # Cost guard: a voice session is closed after this many seconds.
    max_session_seconds: int = 180

    # Where tickets, device faults, unanswered questions and tips are kept.
    # "local": SQLite and files under data_dir and knowledge_dir (development).
    # "firestore": Firestore in google_cloud_project (hosting, where local disk is wiped).
    storage_backend: Literal["local", "firestore"] = "local"
    firestore_database: str = "(default)"

    knowledge_dir: Path = Path("knowledge")
    data_dir: Path = Path("data")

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
