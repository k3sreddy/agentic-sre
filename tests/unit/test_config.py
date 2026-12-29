from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_sre.core.config import Settings


def test_defaults_are_local_and_safe() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_name == "agentic-sre-api"
    assert settings.environment == "development"
    assert settings.log_level == "INFO"
    assert settings.log_json is True
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.docs_enabled is True


def test_environment_variables_use_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTIC_SRE_API_PORT", "9000")
    monkeypatch.setenv("AGENTIC_SRE_LOG_LEVEL", "debug")
    monkeypatch.setenv("AGENTIC_SRE_ENVIRONMENT", "TEST")

    settings = Settings(_env_file=None)

    assert settings.api_port == 9000
    assert settings.log_level == "DEBUG"
    assert settings.environment == "test"


def test_production_disables_interactive_docs() -> None:
    settings = Settings(_env_file=None, environment="production")

    assert settings.docs_enabled is False


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_invalid_port_is_rejected(port: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_port=port)


def test_unknown_environment_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="staging")


def test_unknown_log_level_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="VERBOSE")


def test_ollama_num_threads_is_optional_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None).ollama_num_threads is None
    monkeypatch.setenv("AGENTIC_SRE_OLLAMA_NUM_THREADS", "2")
    assert Settings(_env_file=None).ollama_num_threads == 2
    for invalid in (0, 65):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, ollama_num_threads=invalid)
