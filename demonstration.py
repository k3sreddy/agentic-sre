#!/usr/bin/env python3
"""Runnable end-to-end Agentic SRE demonstration.

Exercises the complete lifecycle through the real HTTP API:

    Alert -> Incident -> Evidence -> AI Investigation -> Policy -> Approval
          -> Allowlisted Kubernetes Execution -> Recovery Verification -> Audit

One positive scenario runs against the isolated local kind cluster
``kind-agentic-sre`` and synthetic workloads in ``agentic-sre-demo``. Negative
scenarios cover every required failure mode with deterministic adapters so the
demonstration is repeatable. All results are persisted to
``docs/demo-results.json``.
"""

from __future__ import annotations

import json
import os
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from agentic_sre.api.app import create_app
from agentic_sre.core.config import Settings
from agentic_sre.execution.k8s import (
    KubernetesActionError,
    KubernetesGateway,
    KubernetesUnavailableError,
    UnavailableGateway,
)
from agentic_sre.llm.providers import FakeProvider
from agentic_sre.persistence.models import Approval, RemediationPlan
from agentic_sre.recovery.verifier import RecoveryVerifier

ROOT = Path(__file__).resolve().parent
DEMO_DATA = ROOT / "demo-data"
RESULTS_PATH = ROOT / "docs" / "demo-results.json"
DEMO_CONTEXT = os.environ.get("AGENTIC_SRE_DEMO_CONTEXT", "kind-agentic-sre")
NAMESPACE = "agentic-sre-demo"
HEALTHY_WORKLOAD = "web"
UNHEALTHY_WORKLOAD = "crash-demo"

TOKENS = {
    "viewer": "local-dev-viewer-token",
    "operator": "local-dev-operator-token",
    "approver": "local-dev-approver-token",
    "admin": "local-dev-admin-token",
}


def auth(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKENS[role]}"}


OPERATOR = auth("operator")
APPROVER = auth("approver")
ADMIN = auth("admin")


class DemoAssertionError(AssertionError):
    """Raised when a scenario does not produce its expected outcome."""


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise DemoAssertionError(message)


def expect_status(response: Any, status_code: int, label: str) -> Any:
    if response.status_code != status_code:
        raise DemoAssertionError(
            f"{label}: expected HTTP {status_code}, got {response.status_code}: "
            f"{response.text[:400]}"
        )
    return response


# ── deterministic adapters for negative scenarios ─────────────────────


class FakeGateway:
    """In-memory healthy Kubernetes gateway for deterministic scenarios."""

    def __init__(self) -> None:
        self.patch_calls: list[tuple[str, str, dict[str, Any]]] = []

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        return {
            "metadata": {
                "uid": f"uid-{name}",
                "name": name,
                "generation": 2,
                "resourceVersion": "10",
            },
            "spec": {
                "replicas": 1,
                "selector": {"matchLabels": {"app": name}},
                "template": {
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
                    }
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
        return []

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        del namespace, label_selector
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
        return []

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        return []

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        return []


class SlowGateway(FakeGateway):
    """Gateway whose patch call exceeds the configured execution timeout."""

    def __init__(self, delay_seconds: float) -> None:
        super().__init__()
        self.delay_seconds = delay_seconds

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        time.sleep(self.delay_seconds)
        return super().patch_deployment(namespace, name, patch)


class UnavailablePatchGateway(FakeGateway):
    """Gateway that fails mutations with KubernetesUnavailableError."""

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        del namespace, name, patch
        raise KubernetesUnavailableError("simulated Kubernetes API outage during mutation")


class OutageGateway(FakeGateway):
    """Gateway that serves reads until an outage is triggered, then fails.

    Simulates a healthy API during investigation and a full API outage at
    remediation time, so evidence collection can succeed before the outage
    while execution fails cleanly afterwards.
    """

    def __init__(self, reason: str) -> None:
        super().__init__()
        self.reason = reason
        self.outage = False

    def _fail_if_outage(self) -> None:
        if self.outage:
            raise KubernetesUnavailableError(self.reason)

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        self._fail_if_outage()
        return super().get_deployment(namespace, name)

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        self._fail_if_outage()
        return super().patch_deployment(namespace, name, patch)

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        self._fail_if_outage()
        return super().list_pods(namespace, label_selector)

    def list_replicasets(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        self._fail_if_outage()
        return super().list_replicasets(namespace, label_selector)

    def list_services(self, namespace: str) -> list[dict[str, Any]]:
        self._fail_if_outage()
        return super().list_services(namespace)

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        self._fail_if_outage()
        return super().list_endpoints(namespace)

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        self._fail_if_outage()
        return super().list_pvcs(namespace)


class CaptureGateway(FakeGateway):
    """Gateway that records mutations but returns a supplied deployment state."""

    def __init__(self) -> None:
        super().__init__()
        self.write_enabled = True

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        if not self.write_enabled:
            raise KubernetesActionError("mutation disabled", retryable=False)
        return super().patch_deployment(namespace, name, patch)


# ── scenario harness ──────────────────────────────────────────────────


@dataclass
class ScenarioResult:
    name: str
    kind: str
    passed: bool
    details: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "passed": self.passed,
            "details": self.details,
            "error": self.error,
        }


def _clean_db_files(name: str) -> Path:
    DEMO_DATA.mkdir(parents=True, exist_ok=True)
    db_path = DEMO_DATA / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            candidate.unlink()
    return db_path


def _settings(db_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "log_level": "WARNING",
        "database_url": f"sqlite:///{db_path}",
        "allowed_namespaces": NAMESPACE,
        "llm_provider": "fake",
        "kube_context": DEMO_CONTEXT,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _prepare(
    client: TestClient,
    *,
    summary: str,
    labels: dict[str, str],
    parameters: dict[str, Any] | None = None,
    operator: dict[str, str] = OPERATOR,
) -> dict[str, Any]:
    alert_response = expect_status(
        client.post(
            "/api/v1/alerts",
            json={
                "uid": f"alert-{uuid.uuid4().hex[:10]}",
                "summary": summary,
                "severity": "warning",
                "labels": labels,
            },
            headers=operator,
        ),
        201,
        "ingest alert",
    )
    incident_id = alert_response.json()["incident"]["id"]
    evidence = expect_status(
        client.post(f"/api/v1/incidents/{incident_id}/evidence", headers=operator),
        201,
        "collect evidence",
    ).json()["items"]
    investigation = expect_status(
        client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=operator),
        201,
        "investigate",
    ).json()
    evaluate_kwargs: dict[str, Any] = {"headers": operator}
    if parameters is not None:
        evaluate_kwargs["json"] = {"parameters": parameters}
    evaluation = expect_status(
        client.post(f"/api/v1/incidents/{incident_id}/evaluate-policy", **evaluate_kwargs),
        201,
        "evaluate policy",
    ).json()
    return {
        "incident_id": incident_id,
        "alert": alert_response.json()["alert"],
        "evidence": evidence,
        "investigation": investigation,
        "decision": evaluation["decision"],
        "plan": evaluation["plan"],
    }


def _request_and_approve(
    client: TestClient, plan_id: str, *, approve: bool = True, ttl_seconds: int | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if ttl_seconds is not None:
        payload["ttl_seconds"] = ttl_seconds
    approval = expect_status(
        client.post(
            f"/api/v1/plans/{plan_id}/approval-requests",
            json=payload,
            headers=OPERATOR,
        ),
        201,
        "request approval",
    ).json()
    decided = expect_status(
        client.post(
            f"/api/v1/approvals/{approval['approval_id']}/decision",
            json={"decision": "approve" if approve else "reject", "comment": "demo decision"},
            headers=APPROVER,
        ),
        200,
        "approval decision",
    ).json()
    return {"approval": approval, "decided": decided}


def _audit_valid(client: TestClient) -> dict[str, Any]:
    return expect_status(
        client.get("/api/v1/audit/verify", headers=ADMIN), 200, "audit verify"
    ).json()


def _wait_for_rollout(
    gateway: KubernetesGateway, namespace: str, name: str, timeout_seconds: float = 120.0
) -> tuple[bool, dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        deployment = gateway.get_deployment(namespace, name)
        meta = deployment.get("metadata", {}) or {}
        spec = deployment.get("spec", {}) or {}
        status = deployment.get("status", {}) or {}
        desired = int(spec.get("replicas", 1) or 0)
        generation = meta.get("generation")
        observed = status.get("observedGeneration")
        selector_labels = ((spec.get("selector") or {}).get("matchLabels")) or {}
        selector = ",".join(f"{k}={v}" for k, v in sorted(selector_labels.items()))
        pods = gateway.list_pods(namespace, selector)
        ready_pods = 0
        for pod in pods:
            pod_status = pod.get("status", {}) or {}
            conditions = pod_status.get("conditions", []) or []
            if pod_status.get("phase") == "Running" and any(
                c.get("type") == "Ready" and c.get("status") == "True" for c in conditions
            ):
                ready_pods += 1
        last = {
            "desired": desired,
            "generation": generation,
            "observedGeneration": observed,
            "updatedReplicas": status.get("updatedReplicas", 0),
            "availableReplicas": status.get("availableReplicas", 0),
            "readyReplicas": status.get("readyReplicas", 0),
            "readyPods": ready_pods,
        }
        converged = (
            desired > 0
            and status.get("updatedReplicas", 0) == desired
            and status.get("availableReplicas", 0) == desired
            and status.get("readyReplicas", 0) == desired
            and (observed is None or generation is None or observed >= generation)
            and ready_pods >= desired
        )
        if converged:
            return True, last
        time.sleep(2)
    return False, last


# ── scenarios ─────────────────────────────────────────────────────────


def scenario_happy_path_kind_recovery() -> ScenarioResult:
    name = "happy_path_kind_recovery"
    db_path = _clean_db_files(name)
    details: dict[str, Any] = {}
    app = create_app(_settings(db_path))
    with TestClient(app) as client:
        gateway = app.state.gateway
        try:
            gateway.get_deployment(NAMESPACE, HEALTHY_WORKLOAD)
        except Exception as exc:  # pragma: no cover - environment failure
            raise DemoAssertionError(
                "demo workloads are not deployed; run scripts/run_kind_demo.sh first: "
                f"{type(exc).__name__}: {exc}"
            ) from exc

        prepared = _prepare(
            client,
            summary="Synthetic alert: Pod CrashLoopBackOff on deployment/web",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        expect(prepared["decision"]["outcome"] == "requires_approval", "policy requires approval")
        plan = prepared["plan"]
        expect(plan is not None, "plan created")
        details["incident_id"] = prepared["incident_id"]
        details["evidence_kinds"] = [item["kind"] for item in prepared["evidence"]]
        details["investigation_success"] = prepared["investigation"]["success"]
        details["investigation_provider"] = prepared["investigation"]["provider"]
        details["policy_outcome"] = prepared["decision"]["outcome"]
        details["plan_id"] = plan["plan_id"]
        details["plan_action"] = plan["action"]
        details["plan_hash"] = plan["plan_hash"]

        approval = _request_and_approve(client, plan["plan_id"])
        expect(approval["decided"]["status"] == "approved", "approval approved")
        details["approval_id"] = approval["approval"]["approval_id"]

        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": plan["plan_id"],
                    "approval_id": approval["approval"]["approval_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "execute",
        ).json()
        details["execution_id"] = execution["execution"]["execution_id"]
        details["execution_status"] = execution["execution"]["status"]
        details["attempt_count"] = len(execution["attempts"])
        expect(execution["execution"]["status"] == "succeeded", "execution succeeded")

        converged, snapshot = _wait_for_rollout(gateway, NAMESPACE, HEALTHY_WORKLOAD)
        details["rollout_snapshot"] = snapshot
        expect(converged, f"deployment rolled out and became ready: {snapshot}")

        verification = expect_status(
            client.post(
                f"/api/v1/incidents/{prepared['incident_id']}/verify-recovery",
                json={
                    "plan_id": plan["plan_id"],
                    "execution_id": execution["execution"]["execution_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "verify recovery",
        ).json()
        details["verification_id"] = verification["verification_id"]
        details["verification_status"] = verification["overall_status"]
        details["checks"] = {
            check["check_name"]: check["status"] for check in verification["checks"]
        }
        expect(verification["overall_status"] == "recovered", "recovery verified")

        incident = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}", headers=ADMIN),
            200,
            "get incident",
        ).json()
        details["incident_status"] = incident["status"]
        expect(incident["status"] == "resolved", "incident resolved")

        audit = _audit_valid(client)
        details["audit_valid"] = audit["valid"]
        details["audit_event_count"] = audit["event_count"]
        expect(audit["valid"] is True, "audit chain valid")

        overview = expect_status(
            client.get("/api/v1/dashboard/overview", headers=ADMIN), 200, "dashboard overview"
        ).json()
        details["dashboard_totals"] = overview["totals"]
        expect(overview["totals"]["incidents"] >= 1, "dashboard returns persisted incidents")
    return ScenarioResult(name=name, kind="positive", passed=True, details=details)


def scenario_ollama_unavailable() -> ScenarioResult:
    name = "ollama_unavailable"
    db_path = _clean_db_files(name)
    app = create_app(
        _settings(
            db_path,
            llm_provider="ollama",
            ollama_base_url="http://127.0.0.1:9",
            llm_timeout_seconds=1.0,
            llm_max_retries=0,
        ),
        gateway=FakeGateway(),
    )
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Ollama unavailable fallback",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        investigation = prepared["investigation"]
        expect(investigation["success"] is False, "investigation fell back deterministically")
        expect(
            investigation["error_type"] == "provider_unavailable", "provider_unavailable recorded"
        )
        expect(
            investigation["hypothesis"] == investigation["baseline_hypothesis"],
            "baseline hypothesis retained",
        )
        expect(
            prepared["plan"] is not None, "policy still produced plan from deterministic evidence"
        )
        audit = _audit_valid(client)
        expect(audit["valid"] is True, "audit chain valid")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "investigation_success": investigation["success"],
                "error_type": investigation["error_type"],
                "hypothesis_retained": investigation["hypothesis"]
                == investigation["baseline_hypothesis"],
                "policy_outcome": prepared["decision"]["outcome"],
                "plan_created": prepared["plan"] is not None,
                "audit_valid": audit["valid"],
            },
        )


def scenario_invalid_investigation_output() -> ScenarioResult:
    name = "invalid_investigation_output"
    db_path = _clean_db_files(name)
    results: dict[str, Any] = {}
    for mode in ("invalid_json", "invalid_schema"):
        mode_db = _clean_db_files(f"{name}-{mode}")
        app = create_app(
            _settings(db_path, database_url=f"sqlite:///{mode_db}"),
            gateway=FakeGateway(),
            provider=FakeProvider(mode=mode),
        )
        with TestClient(app) as client:
            prepared = _prepare(
                client,
                summary=f"Invalid investigation output ({mode})",
                labels={
                    "scenario": "crashloopbackoff",
                    "namespace": NAMESPACE,
                    "target": HEALTHY_WORKLOAD,
                },
            )
            investigation = prepared["investigation"]
            expect(investigation["success"] is False, f"{mode}: investigation rejected")
            expect(
                investigation["error_type"] == "invalid_output", f"{mode}: invalid_output recorded"
            )
            expect(
                investigation["hypothesis"] == investigation["baseline_hypothesis"],
                f"{mode}: baseline retained",
            )
            results[mode] = {
                "success": investigation["success"],
                "error_type": investigation["error_type"],
                "hypothesis_retained": True,
                "policy_outcome": prepared["decision"]["outcome"],
            }
    return ScenarioResult(name=name, kind="negative", passed=True, details=results)


def scenario_invalid_evidence_reference() -> ScenarioResult:
    name = "invalid_evidence_reference"
    db_path = _clean_db_files(name)
    app = create_app(
        _settings(db_path), gateway=FakeGateway(), provider=FakeProvider(mode="bad_citation")
    )
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Invalid evidence reference",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        investigation = prepared["investigation"]
        expect(investigation["success"] is False, "fabricated citation rejected")
        expect(
            investigation["error_type"] == "invalid_evidence_reference",
            "invalid_evidence_reference recorded",
        )
        expect(investigation["cited_evidence_ids"] == [], "uncited fabricated references discarded")
        expect(
            investigation["hypothesis"] == investigation["baseline_hypothesis"],
            "baseline retained",
        )
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "success": investigation["success"],
                "error_type": investigation["error_type"],
                "observed_citations": investigation["cited_evidence_ids"],
                "policy_outcome": prepared["decision"]["outcome"],
            },
        )


def scenario_policy_denial() -> ScenarioResult:
    name = "policy_denial"
    db_path = _clean_db_files(name)
    app = create_app(_settings(db_path), gateway=FakeGateway(), provider=FakeProvider())
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Node NotReady escalation scenario",
            labels={
                "scenario": "node_not_ready",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        expect(prepared["decision"]["outcome"] == "deny", "policy denied unsafe action")
        expect(prepared["plan"] is None, "no plan created for denied scenario")
        incident = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}", headers=ADMIN),
            200,
            "get incident",
        ).json()
        plans = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}/plans", headers=ADMIN),
            200,
            "list plans",
        ).json()["items"]
        expect(plans == [], "no persisted plan for denied scenario")
        expect(incident["status"] == "escalated", "incident escalated")
        audit = _audit_valid(client)
        expect(audit["valid"] is True, "audit chain valid")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "scenario": prepared["decision"]["scenario"],
                "outcome": prepared["decision"]["outcome"],
                "reasoning": prepared["decision"]["reasoning"],
                "plan_created": prepared["plan"] is not None,
                "incident_status": incident["status"],
                "audit_valid": audit["valid"],
            },
        )


def scenario_rejected_approval() -> ScenarioResult:
    name = "rejected_approval"
    db_path = _clean_db_files(name)
    app = create_app(_settings(db_path), gateway=FakeGateway(), provider=FakeProvider())
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Rejected approval scenario",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        plan = prepared["plan"]
        approval = _request_and_approve(client, plan["plan_id"], approve=False)
        expect(approval["decided"]["status"] == "rejected", "approval rejected")
        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": plan["plan_id"],
                    "approval_id": approval["approval"]["approval_id"],
                },
                headers=OPERATOR,
            ),
            403,
            "execute with rejected approval",
        ).json()
        expect(
            execution["error"]["code"] == "approval_not_approved", "approval_not_approved returned"
        )
        executions = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}/executions", headers=ADMIN),
            200,
            "list executions",
        ).json()["items"]
        expect(executions == [], "no execution persisted")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "approval_status": approval["decided"]["status"],
                "execution_http_status": 403,
                "error_code": execution["error"]["code"],
                "execution_persisted": len(executions),
            },
        )


def scenario_expired_approval() -> ScenarioResult:
    name = "expired_approval"
    db_path = _clean_db_files(name)
    app = create_app(_settings(db_path), gateway=FakeGateway(), provider=FakeProvider())
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Expired approval scenario",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        plan = prepared["plan"]
        approval = _request_and_approve(client, plan["plan_id"])
        approval_id = approval["approval"]["approval_id"]
        with app.state.db.session() as session:
            row = session.execute(
                select(Approval).where(Approval.approval_id == approval_id)
            ).scalar_one()
            row.expires_at = datetime.now(UTC) - timedelta(minutes=5)
        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={"plan_id": plan["plan_id"], "approval_id": approval_id},
                headers=OPERATOR,
            ),
            409,
            "execute with expired approval",
        ).json()
        expect(execution["error"]["code"] == "approval_expired", "approval_expired returned")
        executions = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}/executions", headers=ADMIN),
            200,
            "list executions",
        ).json()["items"]
        expect(executions == [], "no execution persisted")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "error_code": execution["error"]["code"],
                "http_status": 409,
                "execution_persisted": len(executions),
            },
        )


def scenario_modified_remediation_plan() -> ScenarioResult:
    name = "modified_remediation_plan"
    db_path = _clean_db_files(name)
    app = create_app(_settings(db_path), gateway=FakeGateway(), provider=FakeProvider())
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Modified plan tamper scenario",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        plan = prepared["plan"]
        approval = _request_and_approve(client, plan["plan_id"])
        approval_id = approval["approval"]["approval_id"]
        with app.state.db.session() as session:
            row = session.execute(
                select(RemediationPlan).where(RemediationPlan.plan_id == plan["plan_id"])
            ).scalar_one()
            row.target_name = "other-deployment"
        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={"plan_id": plan["plan_id"], "approval_id": approval_id},
                headers=OPERATOR,
            ),
            409,
            "execute tampered plan",
        ).json()
        expect(execution["error"]["code"] == "plan_tampered", "plan_tampered returned")
        executions = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}/executions", headers=ADMIN),
            200,
            "list executions",
        ).json()["items"]
        expect(executions == [], "tampered plan not executed")
        audit = _audit_valid(client)
        expect(audit["valid"] is True, "audit chain valid")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "error_code": execution["error"]["code"],
                "http_status": 409,
                "execution_persisted": len(executions),
                "audit_valid": audit["valid"],
            },
        )


def scenario_duplicate_execution() -> ScenarioResult:
    name = "duplicate_execution"
    db_path = _clean_db_files(name)
    app = create_app(_settings(db_path), gateway=FakeGateway(), provider=FakeProvider())
    with TestClient(app) as client:
        first = _prepare(
            client,
            summary="Duplicate execution first incident",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        first_approval = _request_and_approve(client, first["plan"]["plan_id"])
        key = "demo-fixed-idempotency-key"
        first_execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": first["plan"]["plan_id"],
                    "approval_id": first_approval["approval"]["approval_id"],
                    "idempotency_key": key,
                },
                headers=OPERATOR,
            ),
            201,
            "first execution",
        ).json()
        expect(first_execution["execution"]["status"] == "succeeded", "first execution succeeded")

        replay = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": first["plan"]["plan_id"],
                    "approval_id": first_approval["approval"]["approval_id"],
                    "idempotency_key": key,
                },
                headers=OPERATOR,
            ),
            409,
            "replay same approval",
        ).json()

        second = _prepare(
            client,
            summary="Duplicate execution second incident",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        second_approval = _request_and_approve(client, second["plan"]["plan_id"])
        duplicate = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": second["plan"]["plan_id"],
                    "approval_id": second_approval["approval"]["approval_id"],
                    "idempotency_key": key,
                },
                headers=OPERATOR,
            ),
            409,
            "duplicate idempotency key",
        ).json()
        expect(duplicate["error"]["code"] == "duplicate_execution", "duplicate_execution returned")
        expect(
            replay["error"]["code"] in {"approval_already_used", "duplicate_execution"},
            "replay rejected",
        )
        all_executions = expect_status(
            client.get("/api/v1/executions", headers=ADMIN), 200, "list all executions"
        ).json()["items"]
        expect(len(all_executions) == 1, "only one execution persisted")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "first_execution_status": first_execution["execution"]["status"],
                "replay_code": replay["error"]["code"],
                "duplicate_key_code": duplicate["error"]["code"],
                "persisted_executions": len(all_executions),
            },
        )


def scenario_kubernetes_api_unavailable() -> ScenarioResult:
    name = "kubernetes_api_unavailable"
    db_path = _clean_db_files(name)
    gateway = OutageGateway("simulated Kubernetes API outage")
    app = create_app(
        _settings(db_path, execution_max_retries=0),
        gateway=gateway,
        provider=FakeProvider(),
    )
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Kubernetes API unavailable scenario",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        expect(prepared["plan"] is not None, "plan created from alert evidence")
        # The API becomes unavailable after investigation, before remediation.
        gateway.outage = True
        outage_evidence = expect_status(
            client.post(
                f"/api/v1/incidents/{prepared['incident_id']}/evidence",
                headers=OPERATOR,
            ),
            201,
            "collect outage evidence",
        ).json()["items"]
        kinds = [item["kind"] for item in outage_evidence]
        expect("kubernetes_api_status" in kinds, "API outage evidence recorded")
        approval = _request_and_approve(client, prepared["plan"]["plan_id"])
        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": prepared["plan"]["plan_id"],
                    "approval_id": approval["approval"]["approval_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "execute with unavailable cluster",
        ).json()
        expect(execution["execution"]["status"] == "failed", "execution failed cleanly")
        expect(
            "simulated Kubernetes API outage" in (execution["execution"]["error"] or ""),
            "execution error recorded",
        )
        expect(len(execution["attempts"]) >= 1, "attempt persisted")
        audit = _audit_valid(client)
        expect(audit["valid"] is True, "audit chain valid")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "evidence_kinds": kinds,
                "execution_status": execution["execution"]["status"],
                "execution_error": execution["execution"]["error"],
                "attempts": len(execution["attempts"]),
                "audit_valid": audit["valid"],
            },
        )


def scenario_execution_timeout() -> ScenarioResult:
    name = "execution_timeout"
    db_path = _clean_db_files(name)
    app = create_app(
        _settings(
            db_path,
            execution_timeout_seconds=0.05,
            execution_max_retries=0,
        ),
        gateway=SlowGateway(delay_seconds=0.2),
        provider=FakeProvider(),
    )
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Execution timeout scenario",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        approval = _request_and_approve(client, prepared["plan"]["plan_id"])
        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": prepared["plan"]["plan_id"],
                    "approval_id": approval["approval"]["approval_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "execute with timeout",
        ).json()
        expect(execution["execution"]["status"] == "timeout", "execution classified as timeout")
        expect(
            "timeout" in (execution["execution"]["error"] or "").lower(), "timeout error recorded"
        )
        audit = _audit_valid(client)
        expect(audit["valid"] is True, "audit chain valid")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "execution_status": execution["execution"]["status"],
                "execution_error": execution["execution"]["error"],
                "duration_ms": execution["execution"]["duration_ms"],
                "audit_valid": audit["valid"],
            },
        )


def scenario_failed_recovery_verification() -> ScenarioResult:
    name = "failed_recovery_verification"
    db_path = _clean_db_files(name)
    app = create_app(_settings(db_path))
    with TestClient(app) as client:
        gateway = app.state.gateway
        try:
            gateway.get_deployment(NAMESPACE, UNHEALTHY_WORKLOAD)
        except Exception as exc:  # pragma: no cover - environment failure
            raise DemoAssertionError(
                "crash-demo workload is not deployed; run scripts/run_kind_demo.sh first: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        prepared = _prepare(
            client,
            summary="Synthetic alert: CrashLoopBackOff on deployment/crash-demo",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": UNHEALTHY_WORKLOAD,
            },
        )
        approval = _request_and_approve(client, prepared["plan"]["plan_id"])
        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": prepared["plan"]["plan_id"],
                    "approval_id": approval["approval"]["approval_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "execute restart on unhealthy workload",
        ).json()
        expect(execution["execution"]["status"] == "succeeded", "restart patch accepted")
        # Wait until the restarted crash-demo pod actually exhibits its failure
        # (first container restart, lost readiness, failed/pending phase, or no
        # active pod). A fixed sleep can race the fresh pod's brief pre-crash
        # window, where it reports Running/Ready before `exit 1` executes, which
        # would make verification legitimately report "recovered".
        deadline = time.monotonic() + 20.0
        failure_seen = False
        while time.monotonic() < deadline:
            pods = gateway.list_pods(NAMESPACE, f"app={UNHEALTHY_WORKLOAD}")
            active = [
                pod for pod in pods if not (pod.get("metadata") or {}).get("deletionTimestamp")
            ]
            if not active:
                failure_seen = True
                break
            for pod in active:
                status = pod.get("status") or {}
                container_statuses = status.get("containerStatuses") or [{}]
                restarts = int(container_statuses[0].get("restartCount", 0) or 0)
                ready = any(
                    condition.get("type") == "Ready" and condition.get("status") == "True"
                    for condition in status.get("conditions") or []
                )
                if (
                    restarts > 0
                    or not ready
                    or status.get("phase") in {"Failed", "Pending", "Unknown"}
                ):
                    failure_seen = True
                    break
            if failure_seen:
                break
            time.sleep(0.2)
        expect(
            failure_seen,
            "crash-demo failure (restart/lost readiness) not observed within 20s",
        )
        verification = expect_status(
            client.post(
                f"/api/v1/incidents/{prepared['incident_id']}/verify-recovery",
                json={
                    "plan_id": prepared["plan"]["plan_id"],
                    "execution_id": execution["execution"]["execution_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "verify unhealthy workload",
        ).json()
        expect(
            verification["overall_status"]
            in {"not_recovered", "partially_recovered", "verification_failed"},
            "recovery verification did not report success",
        )
        expect(
            verification["overall_status"] != "recovered", "unhealthy workload not marked recovered"
        )
        incident = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}", headers=ADMIN),
            200,
            "get incident",
        ).json()
        expect(incident["status"] != "resolved", "incident not resolved")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "verification_id": verification["verification_id"],
                "overall_status": verification["overall_status"],
                "checks": {c["check_name"]: c["status"] for c in verification["checks"]},
                "incident_status": incident["status"],
                "execution_status": execution["execution"]["status"],
            },
        )


def scenario_verification_failed_unavailable() -> ScenarioResult:
    name = "verification_failed_unavailable"
    db_path = _clean_db_files(name)
    app = create_app(_settings(db_path), gateway=FakeGateway(), provider=FakeProvider())
    with TestClient(app) as client:
        prepared = _prepare(
            client,
            summary="Verification unavailable scenario",
            labels={
                "scenario": "crashloopbackoff",
                "namespace": NAMESPACE,
                "target": HEALTHY_WORKLOAD,
            },
        )
        approval = _request_and_approve(client, prepared["plan"]["plan_id"])
        execution = expect_status(
            client.post(
                "/api/v1/executions",
                json={
                    "plan_id": prepared["plan"]["plan_id"],
                    "approval_id": approval["approval"]["approval_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "execute",
        ).json()
        app.state.service.verifier = RecoveryVerifier(
            UnavailableGateway("simulated API outage during verification")
        )
        verification = expect_status(
            client.post(
                f"/api/v1/incidents/{prepared['incident_id']}/verify-recovery",
                json={
                    "plan_id": prepared["plan"]["plan_id"],
                    "execution_id": execution["execution"]["execution_id"],
                },
                headers=OPERATOR,
            ),
            201,
            "verify with unavailable cluster",
        ).json()
        expect(
            verification["overall_status"] == "verification_failed",
            "verification_failed recorded when checks cannot run",
        )
        incident = expect_status(
            client.get(f"/api/v1/incidents/{prepared['incident_id']}", headers=ADMIN),
            200,
            "get incident",
        ).json()
        expect(incident["status"] == "verification_failed", "incident marked verification_failed")
        return ScenarioResult(
            name=name,
            kind="negative",
            passed=True,
            details={
                "overall_status": verification["overall_status"],
                "incident_status": incident["status"],
                "checks": {c["check_name"]: c["status"] for c in verification["checks"]},
            },
        )


SCENARIOS: tuple[Callable[[], ScenarioResult], ...] = (
    scenario_happy_path_kind_recovery,
    scenario_ollama_unavailable,
    scenario_invalid_investigation_output,
    scenario_invalid_evidence_reference,
    scenario_policy_denial,
    scenario_rejected_approval,
    scenario_expired_approval,
    scenario_modified_remediation_plan,
    scenario_duplicate_execution,
    scenario_kubernetes_api_unavailable,
    scenario_execution_timeout,
    scenario_failed_recovery_verification,
    scenario_verification_failed_unavailable,
)


def main() -> int:
    results: list[ScenarioResult] = []
    for scenario in SCENARIOS:
        name = scenario.__name__.removeprefix("scenario_")
        started = time.monotonic()
        try:
            result = scenario()
        except Exception as exc:
            result = ScenarioResult(
                name=name,
                kind="unknown",
                passed=False,
                error=f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}",
            )
        duration = round(time.monotonic() - started, 2)
        result.details.setdefault("duration_seconds", duration)
        results.append(result)
        marker = "PASS" if result.passed else "FAIL"
        print(f"[{marker}] {result.name} ({result.kind}, {duration}s)")
        if result.error:
            print(f"       {result.error.splitlines()[0]}")

    passed = sum(1 for r in results if r.passed)
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "context": DEMO_CONTEXT,
        "namespace": NAMESPACE,
        "summary": {
            "total": len(results),
            "passed": passed,
            "failed": len(results) - passed,
        },
        "scenarios": [r.to_dict() for r in results],
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(payload, indent=2, sort_keys=False), encoding="utf-8")
    print(f"Results persisted to {RESULTS_PATH} ({passed}/{len(results)} passed)")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
