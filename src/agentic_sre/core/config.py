"""Application configuration loaded from environment variables and an optional .env file."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LLMProviderName = Literal["ollama", "fake", "none"]


class Settings(BaseSettings):
    """Runtime settings for the Agentic SRE platform.

    The ``AGENTIC_SRE_`` prefix keeps platform configuration isolated from unrelated
    environment variables. All defaults are local-only: loopback HTTP binding, a local
    SQLite file for development, no external network dependencies.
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

    # Persistence
    database_url: str = "sqlite:///:memory:"
    auto_create_schema: bool = True
    redis_url: str = ""

    # Authentication (local identity provider)
    auth_tokens: str = ""
    dev_tokens_enabled: bool = True
    # Built-in dev tokens are only safe on a loopback-only listener (or in tests).
    # Binding a non-loopback interface with dev tokens requires this explicit opt-in.
    allow_dev_tokens_on_non_loopback: bool = False

    # LLM / investigation
    llm_provider: LLMProviderName = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2:1b"
    # Optional CPU thread count passed to Ollama's /api/chat options. Matching it to
    # a container's CPU quota avoids thread oversubscription on local Docker hosts.
    ollama_num_threads: int | None = Field(default=None, ge=1, le=64)
    llm_timeout_seconds: float = Field(default=20.0, gt=0, le=300)
    llm_max_retries: int = Field(default=1, ge=0, le=5)

    # Kubernetes executor / verifier scope
    allowed_namespaces: str = "agentic-sre-demo"
    kubeconfig_path: str = ""
    kube_context: str = ""
    execution_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    execution_max_retries: int = Field(default=1, ge=0, le=5)

    # Remediation lifecycle
    plan_ttl_seconds: int = Field(default=86400, gt=0)
    approval_ttl_seconds: int = Field(default=3600, gt=0)

    # Observability
    metrics_enabled: bool = True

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

    @property
    def namespace_list(self) -> tuple[str, ...]:
        """Namespaces the executor and verifier are allowed to touch."""

        return tuple(item.strip() for item in self.allowed_namespaces.split(",") if item.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return process-wide cached settings."""

    return Settings()
