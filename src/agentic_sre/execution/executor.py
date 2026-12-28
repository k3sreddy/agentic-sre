"""Controlled, allowlisted Kubernetes remediation executor."""

from __future__ import annotations

import copy
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from agentic_sre.execution.k8s import (
    KubernetesActionError,
    KubernetesGateway,
    KubernetesUnavailableError,
)
from agentic_sre.policy import ActionType, validate_action_parameters

_DNS_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
_NAMESPACE_PATTERN = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


@dataclass(frozen=True)
class ExecutablePlan:
    """Immutable plan fields needed by the executor."""

    plan_id: str
    plan_hash: str
    action: ActionType
    namespace: str
    target_name: str
    target_uid: str | None
    parameters: dict[str, Any]


@dataclass
class AttemptRecord:
    """Outcome of one bounded executor attempt."""

    attempt_number: int
    status: str
    started_at: datetime
    completed_at: datetime
    duration_ms: float
    error: str | None = None
    output: dict[str, Any] | None = None


@dataclass
class ExecutionResult:
    """Overall executor outcome with per-attempt records."""

    status: str
    error: str | None
    output: dict[str, Any]
    attempts: list[AttemptRecord] = field(default_factory=list)
    duration_ms: float = 0.0


def _deployment_summary(deployment: dict[str, Any]) -> dict[str, Any]:
    metadata = deployment.get("metadata", {}) or {}
    spec = deployment.get("spec", {}) or {}
    status = deployment.get("status", {}) or {}
    containers = (((spec.get("template") or {}).get("spec") or {}).get("containers")) or []
    return {
        "uid": metadata.get("uid"),
        "generation": metadata.get("generation"),
        "resourceVersion": metadata.get("resourceVersion"),
        "replicas": spec.get("replicas"),
        "observedGeneration": status.get("observedGeneration"),
        "updatedReplicas": status.get("updatedReplicas", 0),
        "readyReplicas": status.get("readyReplicas", 0),
        "availableReplicas": status.get("availableReplicas", 0),
        "images": [c.get("image") for c in containers if isinstance(c, dict)],
    }


class RemediationExecutor:
    """Executes only explicitly allowlisted, typed, scoped Kubernetes actions."""

    def __init__(
        self,
        gateway: KubernetesGateway,
        *,
        allowed_namespaces: tuple[str, ...],
        timeout_seconds: float = 60.0,
        max_retries: int = 1,
        retry_delay_seconds: float = 0.2,
    ) -> None:
        self.gateway = gateway
        self.allowed_namespaces = tuple(allowed_namespaces)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.retry_delay_seconds = retry_delay_seconds

    def validate_scope(self, plan: ExecutablePlan) -> list[str]:
        """Validate action allowlist, namespace scope, target name and parameters."""

        errors: list[str] = []
        if plan.action not in ActionType:
            errors.append(f"action '{plan.action}' is not allowlisted")
        if plan.namespace not in self.allowed_namespaces:
            errors.append(f"namespace '{plan.namespace}' is outside the allowlisted scope")
        if not _NAMESPACE_PATTERN.fullmatch(plan.namespace):
            errors.append("namespace is not a valid DNS label")
        if not _DNS_LABEL.fullmatch(plan.target_name):
            errors.append("target_name is not a valid DNS label")
        errors.extend(validate_action_parameters(plan.action, plan.parameters))
        return errors

    def execute(self, plan: ExecutablePlan) -> ExecutionResult:
        """Execute the plan with bounded timeout and retries."""

        started = time.monotonic()
        scope_errors = self.validate_scope(plan)
        now = datetime.now(UTC)
        if scope_errors:
            return ExecutionResult(
                status="failed",
                error="scope validation failed: " + "; ".join(scope_errors),
                output={"errors": scope_errors},
                attempts=[
                    AttemptRecord(
                        attempt_number=1,
                        status="failed",
                        started_at=now,
                        completed_at=now,
                        duration_ms=0.0,
                        error="scope validation failed",
                    )
                ],
                duration_ms=0.0,
            )

        attempts: list[AttemptRecord] = []
        final_status = "failed"
        final_error: str | None = None
        final_output: dict[str, Any] = {}
        deadline = started + self.timeout_seconds
        attempt_number = 0

        while attempt_number <= self.max_retries:
            attempt_number += 1
            attempt_started_mono = time.monotonic()
            attempt_started = datetime.now(UTC)
            if attempt_started_mono >= deadline:
                final_status = "timeout"
                final_error = "execution timeout exceeded before attempt"
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_number,
                        status="timeout",
                        started_at=attempt_started,
                        completed_at=datetime.now(UTC),
                        duration_ms=0.0,
                        error=final_error,
                    )
                )
                break

            try:
                output = self._perform(plan)
            except (KubernetesUnavailableError, KubernetesActionError) as exc:
                elapsed = time.monotonic() - started
                attempt_completed = datetime.now(UTC)
                duration_ms = round((time.monotonic() - attempt_started_mono) * 1000, 2)
                retryable = isinstance(exc, KubernetesUnavailableError) or getattr(
                    exc, "retryable", False
                )
                timed_out = elapsed >= self.timeout_seconds
                attempt_status = "timeout" if timed_out else "failed"
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_number,
                        status=attempt_status,
                        started_at=attempt_started,
                        completed_at=attempt_completed,
                        duration_ms=duration_ms,
                        error=str(exc),
                    )
                )
                final_error = str(exc)
                if timed_out:
                    final_status = "timeout"
                    break
                if retryable and attempt_number <= self.max_retries:
                    if time.monotonic() + self.retry_delay_seconds >= deadline:
                        final_status = "timeout"
                        final_error = "execution timeout exceeded before retry"
                        break
                    if self.retry_delay_seconds > 0:
                        time.sleep(self.retry_delay_seconds)
                    continue
                final_status = "failed"
                break
            except Exception as exc:  # defensive: never crash the workflow
                attempt_completed = datetime.now(UTC)
                duration_ms = round((time.monotonic() - attempt_started_mono) * 1000, 2)
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_number,
                        status="failed",
                        started_at=attempt_started,
                        completed_at=attempt_completed,
                        duration_ms=duration_ms,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )
                final_status = "failed"
                final_error = f"{type(exc).__name__}: {exc}"
                break
            else:
                attempt_completed = datetime.now(UTC)
                duration_ms = round((time.monotonic() - attempt_started_mono) * 1000, 2)
                if time.monotonic() - started >= self.timeout_seconds:
                    attempts.append(
                        AttemptRecord(
                            attempt_number=attempt_number,
                            status="timeout",
                            started_at=attempt_started,
                            completed_at=attempt_completed,
                            duration_ms=duration_ms,
                            error="execution timeout exceeded",
                            output=output,
                        )
                    )
                    final_status = "timeout"
                    final_error = "execution timeout exceeded"
                    break
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_number,
                        status="succeeded",
                        started_at=attempt_started,
                        completed_at=attempt_completed,
                        duration_ms=duration_ms,
                        output=output,
                    )
                )
                final_status = "succeeded"
                final_error = None
                final_output = output
                break

        total_duration_ms = round((time.monotonic() - started) * 1000, 2)
        return ExecutionResult(
            status=final_status,
            error=final_error,
            output=final_output,
            attempts=attempts,
            duration_ms=total_duration_ms,
        )

    # ── typed action handlers ───────────────────────────────────────────

    def _perform(self, plan: ExecutablePlan) -> dict[str, Any]:
        deployment = self.gateway.get_deployment(plan.namespace, plan.target_name)
        metadata = deployment.get("metadata", {}) or {}
        actual_uid = metadata.get("uid")
        if not plan.target_uid:
            raise KubernetesActionError(
                "plan has no target UID; refusing to mutate an unverified target",
                retryable=False,
            )
        if plan.target_uid != actual_uid:
            raise KubernetesActionError(
                "target UID changed since planning (drift detected)",
                retryable=False,
            )
        before = _deployment_summary(deployment)

        if plan.action is ActionType.RESTART_DEPLOYMENT:
            output = self._restart_deployment(plan, before)
        elif plan.action is ActionType.ROLLBACK_DEPLOYMENT:
            output = self._rollback_deployment(plan, deployment, before)
        elif plan.action is ActionType.UPDATE_RESOURCE_LIMITS:
            output = self._update_resource_limits(plan, before, deployment)
        elif plan.action is ActionType.SCALE_DEPLOYMENT:
            output = self._scale_deployment(plan, before)
        else:  # tightened by validate_scope; defensive
            raise KubernetesActionError(f"unsupported action: {plan.action}", retryable=False)
        return output

    def _restart_deployment(self, plan: ExecutablePlan, before: dict[str, Any]) -> dict[str, Any]:
        restarted_at = datetime.now(UTC).isoformat()
        patch = {
            "spec": {
                "template": {
                    "metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": restarted_at}}
                }
            }
        }
        updated = self.gateway.patch_deployment(plan.namespace, plan.target_name, patch)
        return {
            "action": plan.action.value,
            "namespace": plan.namespace,
            "target": plan.target_name,
            "restartedAt": restarted_at,
            "before": before,
            "after": _deployment_summary(updated),
        }

    def _rollback_deployment(
        self, plan: ExecutablePlan, deployment: dict[str, Any], before: dict[str, Any]
    ) -> dict[str, Any]:
        metadata = deployment.get("metadata", {}) or {}
        deployment_uid = metadata.get("uid")
        annotations = metadata.get("annotations", {}) or {}
        current_revision = 0
        try:
            current_revision = int(annotations.get("deployment.kubernetes.io/revision", "0"))
        except (TypeError, ValueError):
            current_revision = 0
        if current_revision <= 0:
            raise KubernetesActionError(
                "current deployment revision is unknown; refusing rollback",
                retryable=False,
            )

        selector_labels = ((deployment.get("spec") or {}).get("selector") or {}).get(
            "matchLabels"
        ) or {}
        selector = ",".join(f"{key}={value}" for key, value in sorted(selector_labels.items()))
        replicasets = self.gateway.list_replicasets(plan.namespace, selector)

        candidates: list[tuple[int, dict[str, Any]]] = []
        for replica_set in replicasets:
            rs_meta = replica_set.get("metadata", {}) or {}
            owners = rs_meta.get("ownerReferences", []) or []
            if (
                owners
                and deployment_uid is not None
                and not any(owner.get("uid") == deployment_uid for owner in owners)
            ):
                continue
            rs_annotations = rs_meta.get("annotations", {}) or {}
            try:
                revision = int(rs_annotations.get("deployment.kubernetes.io/revision", "0"))
            except (TypeError, ValueError):
                continue
            if revision <= 0:
                continue
            candidates.append((revision, replica_set))

        previous: tuple[int, dict[str, Any]] | None = None
        for revision, replica_set in candidates:
            if revision >= current_revision:
                continue
            if previous is None or revision > previous[0]:
                previous = (revision, replica_set)
        if previous is None:
            raise KubernetesActionError(
                "no previous deployment revision is available for rollback",
                retryable=False,
            )

        template = copy.deepcopy((previous[1].get("spec") or {}).get("template") or {})
        template_meta = template.get("metadata", {}) or {}
        clean_template = {
            "metadata": {
                "labels": template_meta.get("labels", {}) or {},
                "annotations": template_meta.get("annotations", {}) or {},
            },
            "spec": template.get("spec", {}) or {},
        }
        patch = {"spec": {"template": clean_template}}
        updated = self.gateway.patch_deployment(plan.namespace, plan.target_name, patch)
        return {
            "action": plan.action.value,
            "namespace": plan.namespace,
            "target": plan.target_name,
            "fromRevision": current_revision,
            "toRevision": previous[0],
            "before": before,
            "after": _deployment_summary(updated),
        }

    def _update_resource_limits(
        self, plan: ExecutablePlan, before: dict[str, Any], deployment: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        params = plan.parameters
        if deployment is not None:
            containers = (
                ((deployment.get("spec") or {}).get("template") or {}).get("spec") or {}
            ).get("containers") or []
            names = {
                container.get("name") for container in containers if isinstance(container, dict)
            }
            if params["container"] not in names:
                raise KubernetesActionError(
                    f"container '{params['container']}' was not found in the target deployment",
                    retryable=False,
                )
        resources: dict[str, Any] = {
            "limits": {
                "memory": params["memory_limit"],
                "cpu": params["cpu_limit"],
            }
        }
        requests: dict[str, str] = {}
        if "memory_request" in params:
            requests["memory"] = params["memory_request"]
        if "cpu_request" in params:
            requests["cpu"] = params["cpu_request"]
        if requests:
            resources["requests"] = requests
        patch = {
            "spec": {
                "template": {
                    "spec": {
                        "containers": [
                            {
                                "name": params["container"],
                                "resources": resources,
                            }
                        ]
                    }
                }
            }
        }
        updated = self.gateway.patch_deployment(plan.namespace, plan.target_name, patch)
        return {
            "action": plan.action.value,
            "namespace": plan.namespace,
            "target": plan.target_name,
            "container": params["container"],
            "resources": resources,
            "before": before,
            "after": _deployment_summary(updated),
        }

    def _scale_deployment(self, plan: ExecutablePlan, before: dict[str, Any]) -> dict[str, Any]:
        replicas = int(plan.parameters["replicas"])
        updated = self.gateway.patch_deployment(
            plan.namespace, plan.target_name, {"spec": {"replicas": replicas}}
        )
        return {
            "action": plan.action.value,
            "namespace": plan.namespace,
            "target": plan.target_name,
            "replicas": replicas,
            "before": before,
            "after": _deployment_summary(updated),
        }
