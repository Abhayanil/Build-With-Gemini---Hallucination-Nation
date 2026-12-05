"""Runtime settings, read from the environment and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""

    # Empty means "use the default chosen in the component that owns the model".
    live_model: str = ""
    text_model: str = ""
    embedding_model: str = ""

    knowledge_dir: Path = Path("knowledge")
    data_dir: Path = Path("data")

    host: str = "127.0.0.1"
    port: int = 8000


@lru_cache
def get_settings() -> Settings:
    return Settings()
