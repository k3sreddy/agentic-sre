from __future__ import annotations

import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentic_sre.api.app import create_app
from agentic_sre.api.middleware import REQUEST_ID_HEADER
from agentic_sre.core.config import Settings


def test_valid_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/health/live", headers={REQUEST_ID_HEADER: "client-request-123"})

    assert response.status_code == 200
    assert response.headers[REQUEST_ID_HEADER] == "client-request-123"


def test_untrusted_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health/live", headers={REQUEST_ID_HEADER: "invalid id; not allowed"})

    assert response.status_code == 200
    header_value = response.headers[REQUEST_ID_HEADER]
    assert header_value != "invalid id; not allowed"
    assert str(uuid.UUID(header_value)) == header_value


def test_request_receives_generated_id_when_header_is_absent(client: TestClient) -> None:
    response = client.get("/health/live")

    header_value = response.headers[REQUEST_ID_HEADER]
    assert str(uuid.UUID(header_value)) == header_value


def test_unhandled_exception_does_not_leak_details(test_settings: Settings) -> None:
    app: FastAPI = create_app(test_settings)

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("sensitive-detail-must-not-leak")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/boom", headers={REQUEST_ID_HEADER: "error-request-1"})

    assert response.status_code == 500
    assert response.headers[REQUEST_ID_HEADER] == "error-request-1"
    assert "sensitive-detail-must-not-leak" not in response.text
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
            "request_id": "error-request-1",
        }
    }
