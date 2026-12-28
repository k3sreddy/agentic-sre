from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from tests.conftest import FakeGateway, auth_headers

from agentic_sre.api.app import create_app
from agentic_sre.core.config import Settings


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/incidents"),
        ("GET", "/api/v1/alerts"),
        ("POST", "/api/v1/alerts"),
        ("GET", "/api/v1/plans"),
        ("GET", "/api/v1/approvals"),
        ("GET", "/api/v1/executions"),
        ("GET", "/api/v1/audit"),
        ("GET", "/api/v1/audit/verify"),
        ("GET", "/api/v1/dashboard/overview"),
        ("GET", "/metrics"),
    ],
)
def test_missing_token_returns_401_with_www_authenticate(
    workflow_client: TestClient, method: str, path: str
) -> None:
    response = workflow_client.request(method, path, json={} if method == "POST" else None)
    assert response.status_code == 401
    assert response.headers.get("www-authenticate") == "Bearer"
    assert response.json()["error"]["code"] == "unauthorized"


def test_invalid_token_returns_401(workflow_client: TestClient) -> None:
    response = workflow_client.get(
        "/api/v1/incidents", headers={"Authorization": "Bearer not-a-real-token"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_non_bearer_authorization_scheme_is_rejected(workflow_client: TestClient) -> None:
    response = workflow_client.get(
        "/api/v1/incidents", headers={"Authorization": "Basic dXNlcjpwYXNz"}
    )
    assert response.status_code == 401


def test_viewer_can_read_but_cannot_mutate(workflow_client: TestClient) -> None:
    assert (
        workflow_client.get("/api/v1/incidents", headers=auth_headers("viewer")).status_code == 200
    )
    assert (
        workflow_client.get(
            "/api/v1/dashboard/overview", headers=auth_headers("viewer")
        ).status_code
        == 200
    )
    assert workflow_client.get("/metrics", headers=auth_headers("viewer")).status_code == 200

    for path, body in (
        ("/api/v1/alerts", {"summary": "viewer cannot alert"}),
        ("/api/v1/plans/plan-x/approval-requests", {}),
        ("/api/v1/approvals/apr-x/decision", {"decision": "approve"}),
        ("/api/v1/executions", {"plan_id": "plan-x", "approval_id": "apr-x"}),
    ):
        response = workflow_client.post(path, json=body, headers=auth_headers("viewer"))
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "forbidden"


def test_operator_can_operate_but_cannot_approve(workflow_client: TestClient) -> None:
    response = workflow_client.post(
        "/api/v1/alerts",
        json={"summary": "CrashLoopBackOff on web", "labels": {"target": "web"}},
        headers=auth_headers("operator"),
    )
    assert response.status_code == 201
    approve = workflow_client.post(
        "/api/v1/approvals/apr-x/decision",
        json={"decision": "approve"},
        headers=auth_headers("operator"),
    )
    assert approve.status_code == 403
    assert approve.json()["error"]["code"] == "forbidden"


def test_approver_cannot_ingest_or_execute(workflow_client: TestClient) -> None:
    assert (
        workflow_client.post(
            "/api/v1/alerts",
            json={"summary": "approver cannot alert"},
            headers=auth_headers("approver"),
        ).status_code
        == 403
    )
    assert (
        workflow_client.post(
            "/api/v1/executions",
            json={"plan_id": "plan-x", "approval_id": "apr-x"},
            headers=auth_headers("approver"),
        ).status_code
        == 403
    )


def test_admin_can_read_and_operate(workflow_client: TestClient) -> None:
    assert (
        workflow_client.post(
            "/api/v1/alerts",
            json={"summary": "admin alert warning"},
            headers=auth_headers("admin"),
        ).status_code
        == 201
    )
    assert (
        workflow_client.get("/api/v1/audit/verify", headers=auth_headers("admin")).status_code
        == 200
    )


def test_explicit_auth_tokens_from_environment_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = json.dumps({"custom-token": {"username": "custom-user", "roles": ["viewer"]}})
    monkeypatch.setenv("AGENTIC_SRE_AUTH_TOKENS", tokens)
    monkeypatch.setenv("AGENTIC_SRE_LLM_PROVIDER", "fake")
    settings = Settings(_env_file=None, environment="test", log_level="WARNING")
    app = create_app(settings, gateway=FakeGateway())
    with TestClient(app) as client:
        assert (
            client.get(
                "/api/v1/incidents", headers={"Authorization": "Bearer custom-token"}
            ).status_code
            == 200
        )
        assert client.get("/api/v1/incidents", headers=auth_headers("admin")).status_code == 401


def test_production_without_tokens_returns_503_on_auth_but_health_stays_up() -> None:
    settings = Settings(
        _env_file=None,
        environment="production",
        log_level="WARNING",
        llm_provider="fake",
        database_url="sqlite:///:memory:",
    )
    app = create_app(settings, gateway=FakeGateway())
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/api/v1/incidents")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "service_unavailable"


def test_correlation_id_headers_are_echoed_and_generated(workflow_client: TestClient) -> None:
    response = workflow_client.get(
        "/api/v1/incidents",
        headers={**auth_headers("viewer"), "X-Request-ID": "req-abc-123"},
    )
    assert response.headers["x-request-id"] == "req-abc-123"
    assert response.headers["x-correlation-id"] == "req-abc-123"
    generated = workflow_client.get("/health/live")
    assert generated.headers["x-request-id"]
    assert generated.headers["x-correlation-id"] == generated.headers["x-request-id"]


def test_dev_tokens_on_non_loopback_require_explicit_opt_in() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        llm_provider="fake",
        api_host="0.0.0.0",  # noqa: S104 - exercises non-loopback guard
    )
    app = create_app(settings, gateway=FakeGateway())
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/api/v1/incidents", headers=auth_headers("viewer"))
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "service_unavailable"


def test_dev_tokens_on_non_loopback_allowed_with_explicit_opt_in() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        llm_provider="fake",
        api_host="0.0.0.0",  # noqa: S104 - exercises non-loopback guard
        allow_dev_tokens_on_non_loopback=True,
    )
    app = create_app(settings, gateway=FakeGateway())
    with TestClient(app) as client:
        assert client.get("/api/v1/incidents", headers=auth_headers("viewer")).status_code == 200


def test_metrics_use_route_template_for_unmatched_paths(workflow_client: TestClient) -> None:
    workflow_client.get("/not-a-real-route/secret-value?token=abc")
    metrics = workflow_client.get("/metrics", headers=auth_headers("viewer")).text
    assert "/not-a-real-route" not in metrics
    assert 'path="unmatched"' in metrics
