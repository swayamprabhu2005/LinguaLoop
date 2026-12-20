from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables / .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    telegram_bot_token: str = ""
    database_url: str = ""
    gemini_model: str = "gemini-2.5-flash"
    reflect_every_n_turns: int = 5
    session_gap_minutes: int = 30
    scheduler_poll_seconds: int = 60
    max_daily_nudges: int = 1
    data_dir: Path = Path("data")
    prompts_dir: Path = Path("prompts")
    assets_dir: Path = Path("assets")


def get_settings() -> Settings:
    """Return a validated Settings instance."""
    return Settings()
