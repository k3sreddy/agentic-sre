from __future__ import annotations

import io
import os
import sys
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from agentic_sre.api.app import create_app
from agentic_sre.core.config import Settings


@pytest.fixture(autouse=True)
def _clean_settings_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests independent from developer shell configuration."""

    for key in list(os.environ):
        if key.startswith("AGENTIC_SRE_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture
def log_sink(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    """Capture structured application logs in memory.

    ``configure_logging`` replaces the root logger handlers with a ``StreamHandler`` bound to
    ``sys.stdout``, so ``sys.stdout`` must be redirected before the application under test is
    created. ``AgenticSRE`` settings and logging state are restored by ``monkeypatch`` after
    the test, so captured output cannot leak into other tests.
    """

    sink = io.StringIO()
    monkeypatch.setattr(sys, "stdout", sink)
    return sink


@pytest.fixture
def test_settings() -> Settings:
    return Settings(_env_file=None, environment="test", log_level="WARNING")


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    app = create_app(test_settings)
    with TestClient(app) as test_client:
        yield test_client
