from __future__ import annotations

import io
import os
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_sre.api.app import create_app
from agentic_sre.core.config import Settings
from agentic_sre.llm.providers import FakeProvider

TOKENS = {
    "viewer": "local-dev-viewer-token",
    "operator": "local-dev-operator-token",
    "approver": "local-dev-approver-token",
    "admin": "local-dev-admin-token",
}


def auth_headers(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKENS[role]}"}


class FakeGateway:
    """In-memory healthy Kubernetes gateway used by unit and API tests."""

    def __init__(self) -> None:
        self.patch_calls: list[tuple[str, str, dict[str, Any]]] = []
        self.deployment_override: dict[str, Any] | None = None
        self.pods_override: list[dict[str, Any]] | None = None
        self.services_override: list[dict[str, Any]] | None = None
        self.endpoints_override: list[dict[str, Any]] | None = None
        self.pvcs_override: list[dict[str, Any]] | None = None
        self.replicasets_override: list[dict[str, Any]] | None = None

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        del namespace
        if self.deployment_override is not None:
            return self.deployment_override
        return {
            "metadata": {
                "uid": f"uid-{name}",
                "name": name,
                "generation": 2,
                "resourceVersion": "10",
                "annotations": {"deployment.kubernetes.io/revision": "2"},
            },
            "spec": {
                "replicas": 1,
                "selector": {"matchLabels": {"app": name}},
                "template": {
                    "metadata": {"labels": {"app": name}},
                    "spec": {
                        "containers": [
                            {
                                "name": "app",
                                "image": "nginx:latest",
                                "resources": {
                                    "limits": {"memory": "128Mi", "cpu": "250m"},
                                    "requests": {"memory": "64Mi", "cpu": "50m"},
                                },
                            }
                        ]
                    },
                },
            },
            "status": {
                "observedGeneration": 2,
                "readyReplicas": 1,
                "availableReplicas": 1,
                "updatedReplicas": 1,
            },
        }

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        self.patch_calls.append((namespace, name, patch))
        return self.get_deployment(namespace, name)

    def list_replicasets(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        del namespace, label_selector
        return list(self.replicasets_override or [])

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        del namespace, label_selector
        if self.pods_override is not None:
            return list(self.pods_override)
        return [
            {
                "metadata": {"name": "app-pod-1"},
                "status": {
                    "phase": "Running",
                    "conditions": [{"type": "Ready", "status": "True"}],
                    "containerStatuses": [{"name": "app", "restartCount": 0}],
                },
            }
        ]

    def list_services(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        if self.services_override is not None:
            return list(self.services_override)
        return []

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        if self.endpoints_override is not None:
            return list(self.endpoints_override)
        return []

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        if self.pvcs_override is not None:
            return list(self.pvcs_override)
        return []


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


@pytest.fixture
def fake_gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def workflow_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        llm_provider="fake",
        allowed_namespaces="agentic-sre-demo",
    )


@pytest.fixture
def workflow_app(workflow_settings: Settings, fake_gateway: FakeGateway) -> Any:

    return create_app(
        workflow_settings,
        gateway=fake_gateway,
        provider=FakeProvider(),
    )


@pytest.fixture
def workflow_client(workflow_app: Any) -> Iterator[TestClient]:
    with TestClient(workflow_app) as test_client:
        yield test_client


@pytest.fixture
def operator_headers() -> dict[str, str]:
    return auth_headers("operator")


@pytest.fixture
def approver_headers() -> dict[str, str]:
    return auth_headers("approver")


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return auth_headers("admin")


@pytest.fixture
def viewer_headers() -> dict[str, str]:
    return auth_headers("viewer")
