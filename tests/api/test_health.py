from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from agentic_sre import __version__
from agentic_sre.api.app import create_app
from agentic_sre.api.middleware import REQUEST_ID_HEADER
from agentic_sre.core.config import Settings

HEALTH_BODY = {
    "status": "ok",
    "service": "agentic-sre-api",
    "version": __version__,
}
READINESS_BODY = {
    "status": "ok",
    "service": "agentic-sre-api",
    "version": __version__,
    "checks": {"application": "ok"},
}


def _is_canonical_uuid(value: str) -> bool:
    return str(uuid.UUID(value)) == value


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == HEALTH_BODY
    assert _is_canonical_uuid(response.headers[REQUEST_ID_HEADER])


def test_liveness_returns_ok(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == HEALTH_BODY
    assert _is_canonical_uuid(response.headers[REQUEST_ID_HEADER])


def test_readiness_returns_application_check(client: TestClient) -> None:
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == READINESS_BODY
    assert _is_canonical_uuid(response.headers[REQUEST_ID_HEADER])


def test_openapi_docs_are_available_outside_production(client: TestClient) -> None:
    docs_response = client.get("/docs")
    schema_response = client.get("/openapi.json")

    assert docs_response.status_code == 200
    assert schema_response.status_code == 200
    schema = schema_response.json()
    assert schema["info"]["version"] == __version__
    assert "/health" in schema["paths"]
    assert "/health/live" in schema["paths"]
    assert "/health/ready" in schema["paths"]


def test_redoc_is_never_registered(client: TestClient) -> None:
    assert client.get("/redoc").status_code == 404


def test_interactive_docs_are_disabled_in_production() -> None:
    settings = Settings(_env_file=None, environment="production", log_level="WARNING")
    app = create_app(settings)

    with TestClient(app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/health").status_code == 200
        assert client.get("/health/live").status_code == 200
