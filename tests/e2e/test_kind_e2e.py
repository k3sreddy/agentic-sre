"""End-to-end test against the isolated local kind cluster.

Gated by ``AGENTIC_SRE_RUN_KIND_E2E=1`` so unit/API test runs stay deterministic
without a cluster. Target context defaults to ``kind-agentic-sre`` and namespace
to ``agentic-sre-demo``; the unrelated ``ai-autonomy-demo`` cluster is never used.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentic_sre.api.app import create_app
from agentic_sre.core.config import Settings
from agentic_sre.execution.k8s import LazyKubernetesGateway
from agentic_sre.recovery.verifier import RecoveryVerifier, VerificationTarget

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENTIC_SRE_RUN_KIND_E2E") != "1",
    reason="AGENTIC_SRE_RUN_KIND_E2E=1 not set; local kind cluster required",
)

CONTEXT = os.environ.get("AGENTIC_SRE_DEMO_CONTEXT", "kind-agentic-sre")
NAMESPACE = "agentic-sre-demo"
OPERATOR = {"Authorization": "Bearer local-dev-operator-token"}
APPROVER = {"Authorization": "Bearer local-dev-approver-token"}
VIEWER = {"Authorization": "Bearer local-dev-viewer-token"}


def wait_for_rollout(gateway: LazyKubernetesGateway, name: str, timeout: float = 90.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        deployment = gateway.get_deployment(NAMESPACE, name)
        desired = int((deployment.get("spec") or {}).get("replicas", 1) or 0)
        status = deployment.get("status") or {}
        meta = deployment.get("metadata") or {}
        if (
            desired > 0
            and status.get("readyReplicas", 0) == desired
            and status.get("availableReplicas", 0) == desired
            and status.get("updatedReplicas", 0) == desired
            and (status.get("observedGeneration") or 0) >= (meta.get("generation") or 0)
        ):
            return True
        time.sleep(2)
    return False


def test_real_cluster_is_isolated_and_demo_workloads_exist(tmp_path: Path) -> None:
    assert CONTEXT != "kind-ai-autonomy-demo"
    gateway = LazyKubernetesGateway(context=CONTEXT)
    web = gateway.get_deployment(NAMESPACE, "web")
    assert (web.get("metadata") or {}).get("name") == "web"
    crash = gateway.get_deployment(NAMESPACE, "crash-demo")
    assert (crash.get("metadata") or {}).get("name") == "crash-demo"


def test_full_recovery_workflow_against_kind(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        database_url=f"sqlite:///{tmp_path / 'e2e.db'}",
        llm_provider="fake",
        allowed_namespaces=NAMESPACE,
        kube_context=CONTEXT,
        execution_timeout_seconds=30.0,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        gateway = app.state.gateway
        assert isinstance(gateway, LazyKubernetesGateway)
        alert = client.post(
            "/api/v1/alerts",
            json={
                "uid": "e2e-kind-alert",
                "summary": "Pod CrashLoopBackOff on deployment web",
                "labels": {
                    "scenario": "crashloopbackoff",
                    "namespace": NAMESPACE,
                    "target": "web",
                },
            },
            headers=OPERATOR,
        )
        assert alert.status_code == 201, alert.text
        incident_id = alert.json()["incident"]["id"]

        evidence = client.post(f"/api/v1/incidents/{incident_id}/evidence", headers=OPERATOR)
        assert evidence.status_code == 201, evidence.text
        kinds = {item["kind"] for item in evidence.json()["items"]}
        assert {"alert_metadata", "deployment", "pods"} <= kinds

        investigation = client.post(
            f"/api/v1/incidents/{incident_id}/investigate", headers=OPERATOR
        )
        assert investigation.status_code == 201
        assert investigation.json()["success"] is True

        evaluation = client.post(
            f"/api/v1/incidents/{incident_id}/evaluate-policy", headers=OPERATOR
        )
        assert evaluation.status_code == 201
        body = evaluation.json()
        assert body["decision"]["outcome"] == "requires_approval"
        plan = body["plan"]
        assert plan["action"] == "restart_deployment"
        assert plan["target_name"] == "web"

        approval_request = client.post(
            f"/api/v1/plans/{plan['plan_id']}/approval-requests",
            json={},
            headers=OPERATOR,
        )
        assert approval_request.status_code == 201
        approval_id = approval_request.json()["approval_id"]
        decision = client.post(
            f"/api/v1/approvals/{approval_id}/decision",
            json={"decision": "approve", "comment": "e2e approval"},
            headers=APPROVER,
        )
        assert decision.status_code == 200
        assert decision.json()["status"] == "approved"

        execution = client.post(
            "/api/v1/executions",
            json={"plan_id": plan["plan_id"], "approval_id": approval_id},
            headers=OPERATOR,
        )
        assert execution.status_code == 201, execution.text
        assert execution.json()["execution"]["status"] == "succeeded"
        execution_id = execution.json()["execution"]["execution_id"]

        assert wait_for_rollout(gateway, "web")

        verification = client.post(
            f"/api/v1/incidents/{incident_id}/verify-recovery",
            json={"plan_id": plan["plan_id"], "execution_id": execution_id},
            headers=OPERATOR,
        )
        assert verification.status_code == 201, verification.text
        outcome = verification.json()
        assert outcome["overall_status"] == "recovered", outcome["checks"]

        incident = client.get(f"/api/v1/incidents/{incident_id}", headers=VIEWER).json()
        assert incident["status"] == "resolved"

        audit = client.get("/api/v1/audit/verify", headers=VIEWER).json()
        assert audit["valid"] is True
        audit_items = client.get("/api/v1/audit", headers=VIEWER).json()["items"]
        actions = {item["action"] for item in audit_items}
        assert {"ingest_alert", "collect_evidence", "investigate", "evaluate_policy"} <= actions
        assert {"request_approval", "approve", "restart_deployment", "verify_recovery"} <= actions

        overview = client.get("/api/v1/dashboard/overview", headers=VIEWER).json()
        assert overview["totals"]["incidents"] == 1
        assert overview["totals"]["executions"] == 1
        assert overview["verification_statuses"]["recovered"] == 1
        assert overview["audit_chain"]["valid"] is True


def test_unhealthy_crash_demo_is_not_marked_recovered(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        database_url=f"sqlite:///{tmp_path / 'e2e-negative.db'}",
        llm_provider="fake",
        allowed_namespaces=NAMESPACE,
        kube_context=CONTEXT,
        execution_timeout_seconds=30.0,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        alert = client.post(
            "/api/v1/alerts",
            json={
                "uid": "e2e-kind-unhealthy",
                "summary": "Pod CrashLoopBackOff on deployment crash-demo",
                "labels": {
                    "scenario": "crashloopbackoff",
                    "namespace": NAMESPACE,
                    "target": "crash-demo",
                },
            },
            headers=OPERATOR,
        )
        incident_id = alert.json()["incident"]["id"]
        client.post(f"/api/v1/incidents/{incident_id}/evidence", headers=OPERATOR)
        client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=OPERATOR)
        plan = client.post(
            f"/api/v1/incidents/{incident_id}/evaluate-policy", headers=OPERATOR
        ).json()["plan"]
        approval = client.post(
            f"/api/v1/plans/{plan['plan_id']}/approval-requests", json={}, headers=OPERATOR
        ).json()
        client.post(
            f"/api/v1/approvals/{approval['approval_id']}/decision",
            json={"decision": "approve"},
            headers=APPROVER,
        )
        execution = client.post(
            "/api/v1/executions",
            json={"plan_id": plan["plan_id"], "approval_id": approval["approval_id"]},
            headers=OPERATOR,
        ).json()["execution"]
        assert execution["status"] == "succeeded"

        # Wait for the restarted pod to crash again before verifying.
        time.sleep(3)
        verifier = RecoveryVerifier(app.state.gateway)
        outcome = verifier.verify(
            VerificationTarget(
                namespace=NAMESPACE, target_name="crash-demo", action="restart_deployment"
            )
        )
        assert outcome.overall_status.value != "recovered"

        verification = client.post(
            f"/api/v1/incidents/{incident_id}/verify-recovery",
            json={"plan_id": plan["plan_id"], "execution_id": execution["execution_id"]},
            headers=OPERATOR,
        )
        assert verification.status_code == 201
        assert verification.json()["overall_status"] != "recovered"
        incident = client.get(f"/api/v1/incidents/{incident_id}", headers=VIEWER).json()
        assert incident["status"] != "resolved"
