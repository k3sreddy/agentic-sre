"""Independent recovery verification using fresh Kubernetes evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from agentic_sre.execution.k8s import KubernetesGateway


class RecoveryStatus(StrEnum):
    """Recovery classification for verification outcomes."""

    RECOVERED = "recovered"
    PARTIALLY_RECOVERED = "partially_recovered"
    NOT_RECOVERED = "not_recovered"
    VERIFICATION_FAILED = "verification_failed"


@dataclass
class CheckResult:
    """Result of a single independent verification check."""

    check_name: str
    status: RecoveryStatus
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)
    applicable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_name": self.check_name,
            "status": self.status.value,
            "detail": self.detail,
            "evidence": self.evidence,
            "applicable": self.applicable,
        }


@dataclass
class VerificationOutcome:
    """Overall recovery classification with all check results."""

    overall_status: RecoveryStatus
    checks: list[CheckResult]
    notes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_status": self.overall_status.value,
            "checks": [check.to_dict() for check in self.checks],
            "notes": self.notes,
        }


@dataclass(frozen=True)
class VerificationTarget:
    """The workload and action context to verify."""

    namespace: str
    target_name: str
    action: str
    parameters: dict[str, Any] = field(default_factory=dict)


def _selector_from_deployment(deployment: dict[str, Any]) -> str:
    labels = (((deployment.get("spec") or {}).get("selector") or {}).get("matchLabels")) or {}
    return ",".join(f"{key}={value}" for key, value in sorted(labels.items()))


def _labels_match(selector: dict[str, Any], labels: dict[str, Any]) -> bool:
    if not selector:
        return False
    return all(labels.get(key) == value for key, value in selector.items())


def classify_recovery(checks: list[CheckResult]) -> RecoveryStatus:
    """Classify overall recovery from individual check statuses.

    Checks that are not applicable to the target (for example a Service check
    on a Deployment with no Service, or a PVC check in a namespace without
    PVCs) are excluded from classification so they cannot mask a failure.

    Rules over applicable checks:
    - No applicable checks -> VERIFICATION_FAILED.
    - All checks RECOVERED -> RECOVERED.
    - Any NOT_RECOVERED with no RECOVERED -> NOT_RECOVERED.
    - Any NOT_RECOVERED with at least one RECOVERED -> PARTIALLY_RECOVERED.
    - Any PARTIALLY_RECOVERED -> PARTIALLY_RECOVERED.
    - Otherwise (all VERIFICATION_FAILED) -> VERIFICATION_FAILED.
    """

    applicable = [check for check in checks if check.applicable]
    if not applicable:
        return RecoveryStatus.VERIFICATION_FAILED
    statuses = [check.status for check in applicable]
    if all(status is RecoveryStatus.RECOVERED for status in statuses):
        return RecoveryStatus.RECOVERED
    if any(status is RecoveryStatus.NOT_RECOVERED for status in statuses):
        if any(status is RecoveryStatus.RECOVERED for status in statuses):
            return RecoveryStatus.PARTIALLY_RECOVERED
        return RecoveryStatus.NOT_RECOVERED
    if any(status is RecoveryStatus.PARTIALLY_RECOVERED for status in statuses):
        return RecoveryStatus.PARTIALLY_RECOVERED
    return RecoveryStatus.VERIFICATION_FAILED


class RecoveryVerifier:
    """Runs independent post-execution checks against fresh cluster state."""

    def __init__(
        self, gateway: KubernetesGateway, verifier_name: str = "recovery-verifier"
    ) -> None:
        self.gateway = gateway
        self.verifier_name = verifier_name

    def verify(self, target: VerificationTarget) -> VerificationOutcome:
        """Run all verification checks and classify the overall outcome."""

        checks = [
            self._run_check(self._check_deployment_rollout, target),
            self._run_check(self._check_pod_readiness, target),
            self._run_check(self._check_resource_health, target),
            self._run_check(self._check_service_availability, target),
            self._run_check(self._check_pvc_capacity, target),
        ]
        overall = classify_recovery(checks)
        failed = [c.check_name for c in checks if c.status is not RecoveryStatus.RECOVERED]
        notes = None if overall is RecoveryStatus.RECOVERED else f"checks not recovered: {failed}"
        return VerificationOutcome(overall_status=overall, checks=checks, notes=notes)

    def _run_check(
        self, check_fn: Callable[[VerificationTarget], CheckResult], target: VerificationTarget
    ) -> CheckResult:
        try:
            return check_fn(target)
        except Exception as exc:
            return CheckResult(
                check_name=getattr(check_fn, "__name__", "unknown").removeprefix("_check_"),
                status=RecoveryStatus.VERIFICATION_FAILED,
                detail=f"verification check failed: {type(exc).__name__}: {exc}",
                evidence={},
                applicable=True,
            )

    # ── individual checks ───────────────────────────────────────────────

    def _check_deployment_rollout(self, target: VerificationTarget) -> CheckResult:
        deployment = self.gateway.get_deployment(target.namespace, target.target_name)
        metadata = deployment.get("metadata", {}) or {}
        spec = deployment.get("spec", {}) or {}
        status = deployment.get("status", {}) or {}
        desired = int(spec.get("replicas", 1) or 0)
        generation = metadata.get("generation")
        observed = status.get("observedGeneration")
        updated = int(status.get("updatedReplicas", 0) or 0)
        available = int(status.get("availableReplicas", 0) or 0)
        ready = int(status.get("readyReplicas", 0) or 0)
        evidence = {
            "desired": desired,
            "updatedReplicas": updated,
            "availableReplicas": available,
            "readyReplicas": ready,
            "generation": generation,
            "observedGeneration": observed,
        }
        converged = (
            desired > 0
            and updated == desired
            and available == desired
            and ready == desired
            and (observed is None or generation is None or observed >= generation)
        )
        if converged:
            return CheckResult(
                check_name="deployment_rollout",
                status=RecoveryStatus.RECOVERED,
                detail=f"deployment {target.target_name} converged at {desired}/{desired} replicas",
                evidence=evidence,
            )
        return CheckResult(
            check_name="deployment_rollout",
            status=RecoveryStatus.NOT_RECOVERED,
            detail=(
                f"deployment {target.target_name} not converged: "
                f"desired={desired} updated={updated} available={available} ready={ready}"
            ),
            evidence=evidence,
        )

    def _matching_pods(
        self, target: VerificationTarget
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        deployment = self.gateway.get_deployment(target.namespace, target.target_name)
        selector = _selector_from_deployment(deployment)
        if not selector:
            # Never fall back to listing every pod in the namespace.
            return deployment, []
        pods = self.gateway.list_pods(target.namespace, selector)
        return deployment, pods

    def _check_pod_readiness(self, target: VerificationTarget) -> CheckResult:
        deployment, pods = self._matching_pods(target)
        desired = int((deployment.get("spec", {}) or {}).get("replicas", 1) or 0)
        active_pods = [
            pod for pod in pods if not (pod.get("metadata", {}) or {}).get("deletionTimestamp")
        ]
        ready = 0
        details: list[dict[str, Any]] = []
        for pod in active_pods:
            pod_name = (pod.get("metadata", {}) or {}).get("name")
            phase = (pod.get("status", {}) or {}).get("phase")
            conditions = (pod.get("status", {}) or {}).get("conditions", []) or []
            is_ready = any(
                condition.get("type") == "Ready" and condition.get("status") == "True"
                for condition in conditions
            )
            if phase == "Running" and is_ready:
                ready += 1
            details.append({"pod": pod_name, "phase": phase, "ready": is_ready})
        evidence = {
            "desired": desired,
            "total": len(active_pods),
            "ready": ready,
            "pods": details,
        }
        if desired > 0 and ready >= desired:
            return CheckResult(
                check_name="pod_readiness",
                status=RecoveryStatus.RECOVERED,
                detail=(
                    f"{ready} of {desired} desired replicas ready across "
                    f"{len(active_pods)} active pod(s)"
                ),
                evidence=evidence,
            )
        return CheckResult(
            check_name="pod_readiness",
            status=RecoveryStatus.NOT_RECOVERED,
            detail=(
                f"{ready}/{desired} desired replicas ready across {len(active_pods)} active pod(s)"
            ),
            evidence=evidence,
        )

    def _check_resource_health(self, target: VerificationTarget) -> CheckResult:
        _deployment, pods = self._matching_pods(target)
        active_pods = [
            pod for pod in pods if not (pod.get("metadata", {}) or {}).get("deletionTimestamp")
        ]
        problems: list[str] = []
        for pod in active_pods:
            pod_name = (pod.get("metadata", {}) or {}).get("name")
            status = pod.get("status", {}) or {}
            if status.get("phase") in {"Failed", "Unknown"}:
                problems.append(f"{pod_name}: phase {status.get('phase')}")
            for container in status.get("containerStatuses", []) or []:
                last_state = container.get("lastState", {}) or {}
                terminated = last_state.get("terminated", {}) or {}
                reason = terminated.get("reason")
                if reason in {"OOMKilled", "Error"} and container.get("restartCount", 0) > 0:
                    problems.append(
                        f"{pod_name}/{container.get('name')}: last termination {reason}"
                    )
        evidence = {"podCount": len(active_pods), "problems": problems}
        if not active_pods:
            return CheckResult(
                check_name="resource_health",
                status=RecoveryStatus.NOT_RECOVERED,
                detail="no active pods found for resource health evaluation",
                evidence=evidence,
            )
        if problems:
            return CheckResult(
                check_name="resource_health",
                status=RecoveryStatus.NOT_RECOVERED,
                detail="resource health problems: " + "; ".join(problems[:5]),
                evidence=evidence,
            )
        return CheckResult(
            check_name="resource_health",
            status=RecoveryStatus.RECOVERED,
            detail=f"no OOMKilled or failed containers across {len(active_pods)} pod(s)",
            evidence=evidence,
        )

    def _check_service_availability(self, target: VerificationTarget) -> CheckResult:
        deployment = self.gateway.get_deployment(target.namespace, target.target_name)
        selector = _selector_from_deployment(deployment)
        selector_labels = ((deployment.get("spec") or {}).get("selector") or {}).get(
            "matchLabels"
        ) or {}
        services = self.gateway.list_services(target.namespace)
        matching_services = [
            service
            for service in services
            if service.get("metadata", {}).get("name") == target.target_name
            or _labels_match(service.get("spec", {}).get("selector", {}) or {}, selector_labels)
        ]
        if not matching_services:
            return CheckResult(
                check_name="service_availability",
                status=RecoveryStatus.RECOVERED,
                detail="no Service selects this workload; availability check not applicable",
                evidence={"applicable": False, "selector": selector},
                applicable=False,
            )
        service_names = {service.get("metadata", {}).get("name") for service in matching_services}
        endpoints = self.gateway.list_endpoints(target.namespace)
        ready_addresses = 0
        for endpoint in endpoints:
            if endpoint.get("metadata", {}).get("name") not in service_names:
                continue
            for subset in endpoint.get("subsets", []) or []:
                ready_addresses += len(subset.get("addresses", []) or [])
        evidence = {
            "services": sorted(name for name in service_names if name),
            "readyAddresses": ready_addresses,
        }
        if ready_addresses > 0:
            return CheckResult(
                check_name="service_availability",
                status=RecoveryStatus.RECOVERED,
                detail=f"service endpoints have {ready_addresses} ready address(es)",
                evidence=evidence,
            )
        return CheckResult(
            check_name="service_availability",
            status=RecoveryStatus.NOT_RECOVERED,
            detail="matching Service has no ready endpoints",
            evidence=evidence,
        )

    def _check_pvc_capacity(self, target: VerificationTarget) -> CheckResult:
        pvcs = self.gateway.list_pvcs(target.namespace)
        if not pvcs:
            return CheckResult(
                check_name="pvc_capacity",
                status=RecoveryStatus.RECOVERED,
                detail="no PersistentVolumeClaims in namespace; capacity check not applicable",
                evidence={"applicable": False, "pvcCount": 0},
                applicable=False,
            )
        unhealthy: list[str] = []
        details: list[dict[str, Any]] = []
        for pvc in pvcs:
            metadata = pvc.get("metadata", {}) or {}
            name = metadata.get("name")
            phase = (pvc.get("status", {}) or {}).get("phase")
            capacity = (pvc.get("status", {}) or {}).get("capacity", {}) or {}
            storage = capacity.get("storage") or (pvc.get("spec", {}) or {}).get(
                "resources", {}
            ).get("requests", {}).get("storage")
            details.append({"pvc": name, "phase": phase, "capacity": storage})
            if phase != "Bound" or not storage:
                unhealthy.append(str(name))
        evidence = {"pvcCount": len(pvcs), "pvcs": details}
        if unhealthy:
            return CheckResult(
                check_name="pvc_capacity",
                status=RecoveryStatus.NOT_RECOVERED,
                detail="persistent volume claims not bound or missing capacity: "
                + ", ".join(unhealthy),
                evidence=evidence,
            )
        return CheckResult(
            check_name="pvc_capacity",
            status=RecoveryStatus.RECOVERED,
            detail=f"{len(pvcs)} persistent volume claim(s) bound with assigned capacity",
            evidence=evidence,
        )
