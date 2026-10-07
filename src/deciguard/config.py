"""Application settings, read from the environment.

One Settings object, built once at startup. Nothing reads os.environ directly:
a single place to look is what makes configuration reviewable.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. See .env.example for the full list."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    deciguard_env: str = "local"
    log_level: str = "INFO"

    # Step 2 wires this to a real pool. Step 1 only reports whether it is set.
    database_url: str = "postgresql://postgres:postgres@localhost:5433/deciguard"


@lru_cache
def get_settings() -> Settings:
    """Cached accessor so settings are parsed once per process."""
    return Settings()
