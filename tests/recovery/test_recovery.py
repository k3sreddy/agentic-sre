from __future__ import annotations

import copy
from typing import Any

from agentic_sre.execution.k8s import KubernetesUnavailableError
from agentic_sre.recovery.verifier import (
    CheckResult,
    RecoveryStatus,
    RecoveryVerifier,
    VerificationTarget,
    classify_recovery,
)

TARGET = VerificationTarget(
    namespace="agentic-sre-demo", target_name="web", action="restart_deployment"
)


def healthy_deployment(replicas: int = 1) -> dict[str, Any]:
    return {
        "metadata": {"name": "web", "generation": 2},
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": {"app": "web"}},
        },
        "status": {
            "observedGeneration": 2,
            "updatedReplicas": replicas,
            "availableReplicas": replicas,
            "readyReplicas": replicas,
        },
    }


def ready_pod(name: str = "web-pod-1", *, ready: bool = True) -> dict[str, Any]:
    return {
        "metadata": {"name": name},
        "status": {
            "phase": "Running",
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
            "containerStatuses": [{"name": "app", "restartCount": 0}],
        },
    }


class RecoveryGateway:
    def __init__(self) -> None:
        self.deployment = healthy_deployment()
        self.pods = [ready_pod()]
        self.services: list[dict[str, Any]] = []
        self.endpoints: list[dict[str, Any]] = []
        self.pvcs: list[dict[str, Any]] = []
        self.raise_on_deployment = False
        self.raise_on_pods = False
        self.raise_on_services = False
        self.raise_on_endpoints = False
        self.raise_on_pvcs = False

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        del namespace, name
        if self.raise_on_deployment:
            raise KubernetesUnavailableError("cluster unavailable")
        return copy.deepcopy(self.deployment)

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        del namespace, name, patch
        raise NotImplementedError

    def list_replicasets(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        del namespace, label_selector
        return []

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        del namespace, label_selector
        if self.raise_on_pods:
            raise KubernetesUnavailableError("pods unavailable")
        return copy.deepcopy(self.pods)

    def list_services(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        if self.raise_on_services:
            raise KubernetesUnavailableError("services unavailable")
        return copy.deepcopy(self.services)

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        if self.raise_on_endpoints:
            raise KubernetesUnavailableError("endpoints unavailable")
        return copy.deepcopy(self.endpoints)

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        if self.raise_on_pvcs:
            raise KubernetesUnavailableError("pvcs unavailable")
        return copy.deepcopy(self.pvcs)


def check(name: str, status: RecoveryStatus, *, applicable: bool = True) -> CheckResult:
    return CheckResult(check_name=name, status=status, detail="d", applicable=applicable)


def test_recovered_when_all_applicable_checks_pass() -> None:
    gateway = RecoveryGateway()
    gateway.services = [
        {
            "metadata": {"name": "web"},
            "spec": {"selector": {"app": "web"}},
        }
    ]
    gateway.endpoints = [
        {"metadata": {"name": "web"}, "subsets": [{"addresses": [{"ip": "10.0.0.1"}]}]}
    ]
    gateway.pvcs = [
        {
            "metadata": {"name": "data"},
            "spec": {"resources": {"requests": {"storage": "1Gi"}}},
            "status": {"phase": "Bound", "capacity": {"storage": "1Gi"}},
        }
    ]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    assert outcome.overall_status is RecoveryStatus.RECOVERED
    assert outcome.notes is None
    statuses = {c.check_name: c.status for c in outcome.checks}
    assert statuses == {
        "deployment_rollout": RecoveryStatus.RECOVERED,
        "pod_readiness": RecoveryStatus.RECOVERED,
        "resource_health": RecoveryStatus.RECOVERED,
        "service_availability": RecoveryStatus.RECOVERED,
        "pvc_capacity": RecoveryStatus.RECOVERED,
    }


def test_partially_recovered_when_pods_not_ready_but_rollout_converged() -> None:
    gateway = RecoveryGateway()
    gateway.pods = [ready_pod(ready=False)]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    assert outcome.overall_status is RecoveryStatus.PARTIALLY_RECOVERED
    statuses = {c.check_name: c.status for c in outcome.checks}
    assert statuses["deployment_rollout"] is RecoveryStatus.RECOVERED
    assert statuses["pod_readiness"] is RecoveryStatus.NOT_RECOVERED
    assert statuses["resource_health"] is RecoveryStatus.RECOVERED
    assert outcome.notes is not None
    assert "pod_readiness" in outcome.notes


def test_not_recovered_when_deployment_and_pods_unhealthy() -> None:
    gateway = RecoveryGateway()
    gateway.deployment = healthy_deployment()
    gateway.deployment["status"] = {
        "observedGeneration": 1,
        "updatedReplicas": 0,
        "availableReplicas": 0,
        "readyReplicas": 0,
    }
    gateway.pods = [
        {
            "metadata": {"name": "web-pod-1"},
            "status": {
                "phase": "Failed",
                "conditions": [{"type": "Ready", "status": "False"}],
                "containerStatuses": [
                    {
                        "name": "app",
                        "restartCount": 2,
                        "lastState": {"terminated": {"reason": "OOMKilled"}},
                    }
                ],
            },
        }
    ]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    assert outcome.overall_status is RecoveryStatus.NOT_RECOVERED
    statuses = {c.check_name: c.status for c in outcome.checks}
    assert statuses["deployment_rollout"] is RecoveryStatus.NOT_RECOVERED
    assert statuses["pod_readiness"] is RecoveryStatus.NOT_RECOVERED
    assert statuses["resource_health"] is RecoveryStatus.NOT_RECOVERED


def test_verification_failed_when_cluster_unavailable() -> None:
    gateway = RecoveryGateway()
    gateway.raise_on_deployment = True
    gateway.raise_on_pods = True
    gateway.raise_on_services = True
    gateway.raise_on_endpoints = True
    gateway.raise_on_pvcs = True
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    assert outcome.overall_status is RecoveryStatus.VERIFICATION_FAILED
    assert all(c.status is RecoveryStatus.VERIFICATION_FAILED for c in outcome.checks)


def test_non_applicable_checks_are_excluded_from_classification() -> None:
    checks = [
        check("deployment_rollout", RecoveryStatus.NOT_RECOVERED),
        check("pod_readiness", RecoveryStatus.NOT_RECOVERED),
        check("resource_health", RecoveryStatus.NOT_RECOVERED),
        check("service_availability", RecoveryStatus.RECOVERED, applicable=False),
        check("pvc_capacity", RecoveryStatus.RECOVERED, applicable=False),
    ]
    assert classify_recovery(checks) is RecoveryStatus.NOT_RECOVERED


def test_classify_recovery_all_outcomes() -> None:
    recovered = check("a", RecoveryStatus.RECOVERED)
    not_recovered = check("b", RecoveryStatus.NOT_RECOVERED)
    partial = check("c", RecoveryStatus.PARTIALLY_RECOVERED)
    failed = check("d", RecoveryStatus.VERIFICATION_FAILED)
    assert classify_recovery([]) is RecoveryStatus.VERIFICATION_FAILED
    assert classify_recovery([recovered]) is RecoveryStatus.RECOVERED
    assert classify_recovery([recovered, not_recovered]) is RecoveryStatus.PARTIALLY_RECOVERED
    assert classify_recovery([not_recovered]) is RecoveryStatus.NOT_RECOVERED
    assert classify_recovery([not_recovered, not_recovered]) is RecoveryStatus.NOT_RECOVERED
    assert classify_recovery([partial, recovered]) is RecoveryStatus.PARTIALLY_RECOVERED
    assert classify_recovery([failed]) is RecoveryStatus.VERIFICATION_FAILED
    assert classify_recovery([failed, not_recovered, not_recovered]) is RecoveryStatus.NOT_RECOVERED
    assert (
        classify_recovery([failed, recovered]) is RecoveryStatus.PARTIALLY_RECOVERED
        or classify_recovery([failed, recovered]) is RecoveryStatus.VERIFICATION_FAILED
    )


def test_rollout_requires_observed_generation_and_replica_counts() -> None:
    gateway = RecoveryGateway()
    gateway.deployment["status"]["observedGeneration"] = 1
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    rollout = next(c for c in outcome.checks if c.check_name == "deployment_rollout")
    assert rollout.status is RecoveryStatus.NOT_RECOVERED
    assert rollout.evidence["generation"] == 2
    assert rollout.evidence["observedGeneration"] == 1


def test_rollout_zero_desired_replicas_not_recovered() -> None:
    gateway = RecoveryGateway()
    gateway.deployment = healthy_deployment(replicas=0)
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    rollout = next(c for c in outcome.checks if c.check_name == "deployment_rollout")
    assert rollout.status is RecoveryStatus.NOT_RECOVERED


def test_pod_readiness_ignores_terminating_pods_and_requires_desired_count() -> None:
    gateway = RecoveryGateway()
    gateway.deployment = healthy_deployment(replicas=2)
    terminating = ready_pod("old-pod", ready=False)
    terminating["metadata"]["deletionTimestamp"] = "2026-08-27T00:00:00Z"
    gateway.pods = [ready_pod("a"), ready_pod("b"), terminating]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    readiness = next(c for c in outcome.checks if c.check_name == "pod_readiness")
    assert readiness.status is RecoveryStatus.RECOVERED
    assert readiness.evidence["total"] == 2
    gateway.pods = [ready_pod("a"), terminating]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    readiness = next(c for c in outcome.checks if c.check_name == "pod_readiness")
    assert readiness.status is RecoveryStatus.NOT_RECOVERED
    assert readiness.evidence["desired"] == 2


def test_pod_readiness_no_pods_not_recovered() -> None:
    gateway = RecoveryGateway()
    gateway.pods = []
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    readiness = next(c for c in outcome.checks if c.check_name == "pod_readiness")
    assert readiness.status is RecoveryStatus.NOT_RECOVERED


def test_resource_health_flags_failed_phase_error_and_oomkilled() -> None:
    gateway = RecoveryGateway()
    gateway.pods = [
        {
            "metadata": {"name": "bad-1"},
            "status": {
                "phase": "Failed",
                "containerStatuses": [
                    {
                        "name": "app",
                        "restartCount": 1,
                        "lastState": {"terminated": {"reason": "Error"}},
                    }
                ],
            },
        },
        {
            "metadata": {"name": "bad-2"},
            "status": {
                "phase": "Running",
                "containerStatuses": [
                    {
                        "name": "app",
                        "restartCount": 3,
                        "lastState": {"terminated": {"reason": "OOMKilled"}},
                    }
                ],
            },
        },
    ]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    health = next(c for c in outcome.checks if c.check_name == "resource_health")
    assert health.status is RecoveryStatus.NOT_RECOVERED
    assert len(health.evidence["problems"]) == 3


def test_resource_health_no_active_pods_not_recovered() -> None:
    gateway = RecoveryGateway()
    gateway.pods = []
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    health = next(c for c in outcome.checks if c.check_name == "resource_health")
    assert health.status is RecoveryStatus.NOT_RECOVERED
    assert "no active pods" in health.detail


def test_service_availability_not_applicable_without_service() -> None:
    gateway = RecoveryGateway()
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    service = next(c for c in outcome.checks if c.check_name == "service_availability")
    assert service.applicable is False
    assert service.status is RecoveryStatus.RECOVERED


def test_service_availability_no_ready_endpoints_not_recovered() -> None:
    gateway = RecoveryGateway()
    gateway.services = [{"metadata": {"name": "web"}, "spec": {"selector": {"app": "web"}}}]
    gateway.endpoints = [{"metadata": {"name": "web"}, "subsets": []}]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    service = next(c for c in outcome.checks if c.check_name == "service_availability")
    assert service.status is RecoveryStatus.NOT_RECOVERED
    assert service.evidence["readyAddresses"] == 0


def test_service_availability_matches_by_name_or_selector() -> None:
    gateway = RecoveryGateway()
    gateway.services = [
        {"metadata": {"name": "web"}, "spec": {}},
        {"metadata": {"name": "other"}, "spec": {"selector": {"app": "web"}}},
        {"metadata": {"name": "unrelated"}, "spec": {"selector": {"app": "other"}}},
    ]
    gateway.endpoints = [
        {
            "metadata": {"name": "other"},
            "subsets": [{"addresses": [{"ip": "1"}, {"ip": "2"}]}],
        }
    ]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    service = next(c for c in outcome.checks if c.check_name == "service_availability")
    assert service.status is RecoveryStatus.RECOVERED
    assert service.evidence["readyAddresses"] == 2
    assert set(service.evidence["services"]) == {"web", "other"}


def test_pvc_capacity_not_applicable_without_pvcs() -> None:
    gateway = RecoveryGateway()
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    pvc = next(c for c in outcome.checks if c.check_name == "pvc_capacity")
    assert pvc.applicable is False
    assert pvc.status is RecoveryStatus.RECOVERED


def test_pvc_capacity_unbound_or_missing_capacity_not_recovered() -> None:
    gateway = RecoveryGateway()
    gateway.pvcs = [
        {"metadata": {"name": "pending"}, "status": {"phase": "Pending"}},
        {
            "metadata": {"name": "bound-no-capacity"},
            "spec": {"resources": {"requests": {}}},
            "status": {"phase": "Bound", "capacity": {}},
        },
    ]
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    pvc = next(c for c in outcome.checks if c.check_name == "pvc_capacity")
    assert pvc.status is RecoveryStatus.NOT_RECOVERED
    assert "pending" in pvc.detail
    assert "bound-no-capacity" in pvc.detail


def test_to_dict_shapes() -> None:
    outcome = RecoveryVerifier(RecoveryGateway()).verify(TARGET)
    payload = outcome.to_dict()
    assert payload["overall_status"] == "recovered"
    assert len(payload["checks"]) == 5
    assert all(
        {"check_name", "status", "detail", "evidence", "applicable"} <= set(c)
        for c in payload["checks"]
    )


def test_verification_failed_with_recovered_check_is_verification_failed() -> None:
    assert (
        classify_recovery(
            [
                check("failed", RecoveryStatus.VERIFICATION_FAILED),
                check("recovered", RecoveryStatus.RECOVERED),
            ]
        )
        is RecoveryStatus.VERIFICATION_FAILED
    )


def test_empty_deployment_selector_does_not_list_namespace_pods() -> None:
    class RecordingGateway(RecoveryGateway):
        def __init__(self) -> None:
            super().__init__()
            self.listed = False

        def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
            self.listed = True
            return super().list_pods(namespace, label_selector)

    gateway = RecordingGateway()
    gateway.deployment["spec"]["selector"] = {"matchLabels": {}}
    outcome = RecoveryVerifier(gateway).verify(TARGET)
    assert gateway.listed is False
    statuses = {c.check_name: c.status for c in outcome.checks}
    assert statuses["pod_readiness"] is RecoveryStatus.NOT_RECOVERED
    assert statuses["resource_health"] is RecoveryStatus.NOT_RECOVERED
    assert outcome.overall_status is RecoveryStatus.PARTIALLY_RECOVERED
