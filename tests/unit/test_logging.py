from __future__ import annotations

import io
import json

import structlog

from agentic_sre.core.logging import configure_logging


def test_json_logging_emits_structured_event() -> None:
    stream = io.StringIO()
    configure_logging("INFO", json_logs=True, stream=stream)

    structlog.get_logger("test").info("test.event", count=2)

    lines = [line for line in stream.getvalue().splitlines() if line.strip()]
    assert lines
    record = json.loads(lines[-1])
    assert record["event"] == "test.event"
    assert record["count"] == 2
    assert record["level"] == "info"
    assert record["logger"] == "test"
    assert "timestamp" in record


def test_console_logging_is_supported() -> None:
    stream = io.StringIO()
    configure_logging("INFO", json_logs=False, stream=stream)

    structlog.get_logger("test").info("console.event", value="visible")

    output = stream.getvalue()
    assert "console.event" in output
    assert "visible" in output
