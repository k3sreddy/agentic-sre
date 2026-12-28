from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import FakeGateway, auth_headers

from agentic_sre.api.app import create_app
from agentic_sre.core.config import Settings
from agentic_sre.llm.providers import FakeProvider
from agentic_sre.persistence.models import Approval, RemediationPlan
from agentic_sre.workflow.service import ServiceError

OPERATOR = auth_headers("operator")
APPROVER = auth_headers("approver")
VIEWER = auth_headers("viewer")


class BlockingGateway(FakeGateway):
    """Blocks the first patch after entering it so another request can race."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        self.entered.set()
        if not self.release.wait(timeout=10):
            raise TimeoutError("test did not release blocking gateway")
        return super().patch_deployment(namespace, name, patch)


def _settings(db_path: str) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        llm_provider="fake",
        allowed_namespaces="agentic-sre-demo",
        database_url=f"sqlite:///{db_path}",
        auto_create_schema=True,
    )


def _prepare(client: TestClient, uid: str) -> tuple[int, str]:
    ingested = client.post(
        "/api/v1/alerts",
        json={
            "uid": uid,
            "summary": "Pod CrashLoopBackOff on deployment web",
            "labels": {
                "scenario": "crashloopbackoff",
                "namespace": "agentic-sre-demo",
                "target": "web",
            },
        },
        headers=OPERATOR,
    )
    assert ingested.status_code == 201, ingested.text
    incident_id = ingested.json()["incident"]["id"]
    assert (
        client.post(f"/api/v1/incidents/{incident_id}/evidence", headers=OPERATOR).status_code
        == 201
    )
    assert (
        client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=OPERATOR).status_code
        == 201
    )
    evaluation = client.post(f"/api/v1/incidents/{incident_id}/evaluate-policy", headers=OPERATOR)
    assert evaluation.status_code == 201, evaluation.text
    plan_id = evaluation.json()["plan"]["plan_id"]
    requested = client.post(f"/api/v1/plans/{plan_id}/approval-requests", json={}, headers=OPERATOR)
    assert requested.status_code == 201, requested.text
    decided = client.post(
        f"/api/v1/approvals/{requested.json()['approval_id']}/decision",
        json={"decision": "approve"},
        headers=APPROVER,
    )
    assert decided.status_code == 200, decided.text
    return incident_id, plan_id


def test_concurrent_execution_consumes_single_use_approval_once(tmp_path: Any) -> None:
    gateway = BlockingGateway()
    app = create_app(
        _settings(str(tmp_path / "concurrent.db")), gateway=gateway, provider=FakeProvider()
    )
    with TestClient(app) as client:
        incident_id, plan_id = _prepare(client, "race-approval")
        approval_id = client.post(
            f"/api/v1/plans/{plan_id}/approval-requests", json={}, headers=OPERATOR
        )
        # The plan is already approved awaiting decision, so a second request must be refused.
        assert approval_id.status_code == 409
        assert approval_id.json()["error"]["code"] == "invalid_plan_state"

        approvals = client.get("/api/v1/approvals", headers=VIEWER).json()["items"]
        approval_id = next(item["approval_id"] for item in approvals if item["plan_id"] == plan_id)
        service = app.state.service

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(service.execute_plan, plan_id, approval_id, actor="local-operator")
            assert gateway.entered.wait(timeout=5)

            def second_call() -> str:
                try:
                    service.execute_plan(plan_id, approval_id, actor="local-operator")
                except ServiceError as exc:
                    return exc.code
                return "no-error"

            second = pool.submit(second_call)
            second_code = second.result(timeout=10)
            gateway.release.set()
            result = first.result(timeout=10)

        assert result["execution"]["status"] == "succeeded"
        assert second_code == "approval_already_used"
        assert len(gateway.patch_calls) == 1
        executions = client.get("/api/v1/executions", headers=VIEWER).json()["items"]
        assert len(executions) == 1
        incident = client.get(f"/api/v1/incidents/{incident_id}", headers=VIEWER).json()
        assert incident["status"] == "executed"
        assert client.get("/api/v1/audit/verify", headers=VIEWER).json()["valid"] is True


def test_second_approval_for_same_plan_cannot_decide_or_execute(tmp_path: Any) -> None:
    app = create_app(
        _settings(str(tmp_path / "second-approval.db")),
        gateway=FakeGateway(),
        provider=FakeProvider(),
    )
    with TestClient(app) as client:
        _, plan_id = _prepare(client, "second-approval")
        with app.state.db.session() as session:
            plan_row = session.execute(
                select(RemediationPlan).where(RemediationPlan.plan_id == plan_id)
            ).scalar_one()
            session.add(
                Approval(
                    approval_id="apr-forged-pending",
                    plan_id=plan_id,
                    decision_id=plan_row.decision_id,
                    plan_hash=plan_row.plan_hash,
                    incident_id=plan_row.incident_id,
                    requested_by="local-operator",
                    status="pending",
                    expires_at=datetime.now(UTC).replace(year=datetime.now(UTC).year + 1),
                    created_at=datetime.now(UTC),
                )
            )
        decision = client.post(
            "/api/v1/approvals/apr-forged-pending/decision",
            json={"decision": "approve"},
            headers=APPROVER,
        )
        assert decision.status_code == 409
        assert decision.json()["error"]["code"] == "plan_not_awaiting_approval"


def test_evidence_collection_skips_namespace_outside_allowlist() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        llm_provider="fake",
        allowed_namespaces="agentic-sre-demo",
    )
    app = create_app(settings, gateway=FakeGateway(), provider=FakeProvider())
    with TestClient(app) as client:
        ingested = client.post(
            "/api/v1/alerts",
            json={
                "uid": "cross-ns",
                "summary": "Pod CrashLoopBackOff",
                "labels": {
                    "scenario": "crashloopbackoff",
                    "namespace": "kube-system",
                    "target": "coredns",
                },
            },
            headers=OPERATOR,
        )
        assert ingested.status_code == 201
        incident_id = ingested.json()["incident"]["id"]
        evidence = client.post(f"/api/v1/incidents/{incident_id}/evidence", headers=OPERATOR)
        assert evidence.status_code == 201
        kinds = [item["kind"] for item in evidence.json()["items"]]
        assert "namespace_scope_denied" in kinds
        assert "deployment" not in kinds
