"""Application configuration loaded from environment variables and an optional .env file."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Runtime settings for the Agentic SRE API.

    The ``AGENTIC_SRE_`` prefix keeps platform configuration isolated from unrelated
    environment variables. Secrets are intentionally not part of the Phase 1 settings.
    """

    model_config = SettingsConfigDict(
        env_prefix="AGENTIC_SRE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        frozen=True,
    )

    app_name: str = "agentic-sre-api"
    environment: Environment = "development"
    log_level: LogLevel = "INFO"
    log_json: bool = True
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)

    @field_validator("environment", mode="before")
    @classmethod
    def _normalise_environment(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @property
    def docs_enabled(self) -> bool:
        """Interactive API documentation is disabled in production by default."""

        return self.environment != "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return process-wide cached settings."""

    return Settings()
