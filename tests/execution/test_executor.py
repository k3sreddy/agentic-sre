from __future__ import annotations

import copy
import time
from typing import Any, cast

import pytest

from agentic_sre.execution.executor import ExecutablePlan, RemediationExecutor
from agentic_sre.execution.k8s import (
    KubernetesActionError,
    KubernetesUnavailableError,
    LazyKubernetesGateway,
    UnavailableGateway,
)
from agentic_sre.policy import ActionType


def deployment(
    *,
    uid: str = "uid-web",
    name: str = "web",
    revision: int = 2,
    replicas: int = 1,
) -> dict[str, Any]:
    return {
        "metadata": {
            "uid": uid,
            "name": name,
            "generation": 2,
            "resourceVersion": "10",
            "annotations": {"deployment.kubernetes.io/revision": str(revision)},
        },
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": {
                    "containers": [
                        {
                            "name": "app",
                            "image": "nginx:1.27",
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
            "readyReplicas": replicas,
            "availableReplicas": replicas,
            "updatedReplicas": replicas,
        },
    }


class ExecutorGateway:
    def __init__(self) -> None:
        self.current = deployment(revision=2)
        self.replicasets: list[dict[str, Any]] = [
            {
                "metadata": {
                    "name": "web-old",
                    "annotations": {"deployment.kubernetes.io/revision": "1"},
                    "ownerReferences": [{"uid": "uid-web"}],
                },
                "spec": {
                    "template": {
                        "metadata": {"labels": {"app": "web"}},
                        "spec": {"containers": [{"name": "app", "image": "nginx:1.26"}]},
                    }
                },
            },
            {
                "metadata": {
                    "name": "web-new",
                    "annotations": {"deployment.kubernetes.io/revision": "2"},
                    "ownerReferences": [{"uid": "uid-web"}],
                },
                "spec": {
                    "template": {
                        "metadata": {"labels": {"app": "web"}},
                        "spec": {"containers": [{"name": "app", "image": "nginx:1.27"}]},
                    }
                },
            },
        ]
        self.patches: list[tuple[str, str, dict[str, Any]]] = []
        self.failures: list[Exception] = []
        self.patch_delay = 0.0
        self.return_uid: str | None = None

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        del namespace, name
        result = copy.deepcopy(self.current)
        if self.return_uid is not None:
            result["metadata"]["uid"] = self.return_uid
        return result

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        if self.patch_delay:
            time.sleep(self.patch_delay)
        if self.failures:
            raise self.failures.pop(0)
        self.patches.append((namespace, name, patch))
        result = copy.deepcopy(self.current)
        result["metadata"]["resourceVersion"] = "11"
        if "replicas" in patch.get("spec", {}):
            result["spec"]["replicas"] = patch["spec"]["replicas"]
            result["status"]["readyReplicas"] = patch["spec"]["replicas"]
        template = patch.get("spec", {}).get("template") or {}
        template_annotations = (template.get("metadata") or {}).get("annotations") or {}
        if template_annotations:
            metadata = result["spec"]["template"].setdefault("metadata", {})
            metadata.setdefault("annotations", {}).update(template_annotations)
        containers = (template.get("spec") or {}).get("containers")
        if containers:
            result["spec"]["template"]["spec"]["containers"][0].update(
                {k: v for k, v in containers[0].items() if k != "resources"}
            )
            if "resources" in containers[0]:
                result["spec"]["template"]["spec"]["containers"][0]["resources"] = containers[0][
                    "resources"
                ]
        return result

    def list_replicasets(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        del namespace, label_selector
        return copy.deepcopy(self.replicasets)

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        del namespace, label_selector
        return []

    def list_services(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        return []

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        return []

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        del namespace
        return []


def plan(
    action: ActionType = ActionType.RESTART_DEPLOYMENT,
    *,
    namespace: str = "agentic-sre-demo",
    target_name: str = "web",
    parameters: dict[str, Any] | None = None,
    target_uid: str | None = "uid-web",
) -> ExecutablePlan:
    return ExecutablePlan(
        plan_id="plan-1",
        plan_hash="hash",
        action=action,
        namespace=namespace,
        target_name=target_name,
        target_uid=target_uid,
        parameters=parameters if parameters is not None else {},
    )


def executor(
    gateway: ExecutorGateway,
    *,
    timeout_seconds: float = 5.0,
    max_retries: int = 1,
    retry_delay_seconds: float = 0.0,
    allowed_namespaces: tuple[str, ...] = ("agentic-sre-demo",),
) -> RemediationExecutor:
    return RemediationExecutor(
        gateway,
        allowed_namespaces=allowed_namespaces,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        retry_delay_seconds=retry_delay_seconds,
    )


def test_restart_deployment_patches_restarted_at_annotation() -> None:
    gateway = ExecutorGateway()
    result = executor(gateway).execute(plan(ActionType.RESTART_DEPLOYMENT))
    assert result.status == "succeeded"
    assert result.error is None
    assert len(result.attempts) == 1
    assert result.attempts[0].status == "succeeded"
    assert len(gateway.patches) == 1
    namespace, name, patch = gateway.patches[0]
    assert (namespace, name) == ("agentic-sre-demo", "web")
    annotation = patch["spec"]["template"]["metadata"]["annotations"][
        "kubectl.kubernetes.io/restartedAt"
    ]
    assert annotation
    assert result.output["action"] == "restart_deployment"
    assert result.output["before"]["replicas"] == 1


def test_update_resource_limits_patches_container_resources() -> None:
    gateway = ExecutorGateway()
    parameters = {
        "container": "app",
        "memory_limit": "256Mi",
        "cpu_limit": "500m",
        "memory_request": "64Mi",
        "cpu_request": "50m",
    }
    result = executor(gateway).execute(
        plan(ActionType.UPDATE_RESOURCE_LIMITS, parameters=parameters)
    )
    assert result.status == "succeeded"
    patch = gateway.patches[0][2]
    container = patch["spec"]["template"]["spec"]["containers"][0]
    assert container["name"] == "app"
    assert container["resources"]["limits"] == {"memory": "256Mi", "cpu": "500m"}
    assert container["resources"]["requests"] == {"memory": "64Mi", "cpu": "50m"}
    assert result.output["container"] == "app"


def test_update_resource_limits_without_requests_only_sets_limits() -> None:
    gateway = ExecutorGateway()
    result = executor(gateway).execute(
        plan(
            ActionType.UPDATE_RESOURCE_LIMITS,
            parameters={"container": "app", "memory_limit": "256Mi", "cpu_limit": "500m"},
        )
    )
    assert result.status == "succeeded"
    resources = gateway.patches[0][2]["spec"]["template"]["spec"]["containers"][0]["resources"]
    assert "requests" not in resources


def test_scale_deployment_sets_replicas() -> None:
    gateway = ExecutorGateway()
    result = executor(gateway).execute(
        plan(ActionType.SCALE_DEPLOYMENT, parameters={"replicas": 3})
    )
    assert result.status == "succeeded"
    assert gateway.patches[0][2] == {"spec": {"replicas": 3}}
    assert result.output["replicas"] == 3


def test_rollback_uses_previous_revision_template() -> None:
    gateway = ExecutorGateway()
    result = executor(gateway).execute(plan(ActionType.ROLLBACK_DEPLOYMENT))
    assert result.status == "succeeded"
    assert result.output["fromRevision"] == 2
    assert result.output["toRevision"] == 1
    patch = gateway.patches[0][2]
    image = patch["spec"]["template"]["spec"]["containers"][0]["image"]
    assert image == "nginx:1.26"


def test_rollback_without_previous_revision_fails() -> None:
    gateway = ExecutorGateway()
    gateway.replicasets = [gateway.replicasets[1]]  # only current revision
    result = executor(gateway).execute(plan(ActionType.ROLLBACK_DEPLOYMENT))
    assert result.status == "failed"
    assert result.error is not None
    assert "no previous deployment revision" in result.error
    assert gateway.patches == []


def test_rollback_ignores_replicasets_without_revision_or_owner() -> None:
    gateway = ExecutorGateway()
    gateway.replicasets.extend(
        [
            {"metadata": {"name": "no-rev"}},
            {
                "metadata": {
                    "name": "other-owner",
                    "annotations": {"deployment.kubernetes.io/revision": "9"},
                    "ownerReferences": [{"uid": "other"}],
                },
                "spec": {"template": {"spec": {"containers": []}}},
            },
            {
                "metadata": {
                    "name": "bad-rev",
                    "annotations": {"deployment.kubernetes.io/revision": "x"},
                }
            },
        ]
    )
    result = executor(gateway).execute(plan(ActionType.ROLLBACK_DEPLOYMENT))
    assert result.status == "succeeded"
    assert result.output["toRevision"] == 1


def test_rollback_when_current_revision_missing_selects_highest() -> None:
    gateway = ExecutorGateway()
    gateway.current["metadata"]["annotations"] = {}
    result = executor(gateway).execute(plan(ActionType.ROLLBACK_DEPLOYMENT))
    # No explicit current revision: highest known revision is 2; no strictly lower
    # revision exists only if selected candidate equals current; here rollback fails.
    assert result.status == "failed"
    assert result.error is not None


def test_scope_validation_rejects_out_of_scope_namespace() -> None:
    gateway = ExecutorGateway()
    result = executor(gateway).execute(plan(namespace="kube-system"))
    assert result.status == "failed"
    assert result.error is not None
    assert "outside the allowlisted scope" in result.error
    assert result.attempts[0].status == "failed"
    assert gateway.patches == []


@pytest.mark.parametrize(
    ("namespace", "target", "expected"),
    [
        ("Bad_Namespace", "web", "valid DNS label"),
        ("agentic-sre-demo", "Bad_Target", "valid DNS label"),
        ("agentic-sre-demo", "web", "unexpected parameters"),
    ],
)
def test_scope_validation_rejects_invalid_names_and_parameters(
    namespace: str, target: str, expected: str
) -> None:
    gateway = ExecutorGateway()
    result = executor(gateway).execute(
        plan(
            ActionType.RESTART_DEPLOYMENT,
            namespace=namespace,
            target_name=target,
            parameters={"unexpected": True},
        )
    )
    assert result.status == "failed"
    assert result.error is not None
    assert expected in result.error
    assert gateway.patches == []


def test_scope_validation_rejects_unknown_action() -> None:
    gateway = ExecutorGateway()
    bad = plan(ActionType.RESTART_DEPLOYMENT)
    bad = ExecutablePlan(
        plan_id=bad.plan_id,
        plan_hash=bad.plan_hash,
        action=cast(ActionType, "delete_namespace"),
        namespace=bad.namespace,
        target_name=bad.target_name,
        target_uid=bad.target_uid,
        parameters={},
    )
    result = executor(gateway).execute(bad)
    assert result.status == "failed"
    assert result.error is not None
    assert "not allowlisted" in result.error
    assert gateway.patches == []


def test_uid_drift_detection_blocks_mutation() -> None:
    gateway = ExecutorGateway()
    gateway.return_uid = "uid-recreated"
    result = executor(gateway).execute(plan(target_uid="uid-old"))
    assert result.status == "failed"
    assert result.error is not None
    assert "UID changed" in result.error
    assert gateway.patches == []


def test_uid_not_set_in_plan_fails_closed() -> None:
    gateway = ExecutorGateway()
    gateway.return_uid = "uid-other"
    result = executor(gateway).execute(plan(target_uid=None))
    assert result.status == "failed"
    assert result.error is not None
    assert "no target UID" in result.error
    assert gateway.patches == []


def test_retryable_unavailable_error_is_retried_then_succeeds() -> None:
    gateway = ExecutorGateway()
    gateway.failures = [KubernetesUnavailableError("temporary API outage")]
    result = executor(gateway, max_retries=1).execute(plan())
    assert result.status == "succeeded"
    assert len(result.attempts) == 2
    assert result.attempts[0].status == "failed"
    assert result.attempts[1].status == "succeeded"
    assert len(gateway.patches) == 1


def test_retryable_error_exhausts_retries() -> None:
    gateway = ExecutorGateway()
    gateway.failures = [
        KubernetesUnavailableError("outage 1"),
        KubernetesUnavailableError("outage 2"),
        KubernetesUnavailableError("outage 3"),
    ]
    result = executor(gateway, max_retries=1).execute(plan())
    assert result.status == "failed"
    assert len(result.attempts) == 2
    assert "outage 2" in (result.error or "")


def test_non_retryable_action_error_is_not_retried() -> None:
    gateway = ExecutorGateway()
    gateway.failures = [
        KubernetesActionError("conflict", retryable=False),
        KubernetesActionError("should not be reached", retryable=False),
    ]
    result = executor(gateway, max_retries=3).execute(plan())
    assert result.status == "failed"
    assert len(result.attempts) == 1
    assert "conflict" in (result.error or "")


def test_unexpected_exception_is_captured_as_failed_attempt() -> None:
    gateway = ExecutorGateway()
    gateway.failures = [RuntimeError("unexpected gateway bug")]
    result = executor(gateway).execute(plan())
    assert result.status == "failed"
    assert result.error is not None
    assert "RuntimeError" in result.error
    assert len(result.attempts) == 1


def test_slow_success_exceeding_timeout_is_classified_timeout() -> None:
    gateway = ExecutorGateway()
    gateway.patch_delay = 0.15
    result = executor(gateway, timeout_seconds=0.05, max_retries=0).execute(plan())
    assert result.status == "timeout"
    assert result.error == "execution timeout exceeded"
    assert result.attempts[0].status == "timeout"


def test_slow_failure_exceeding_timeout_is_classified_timeout() -> None:
    gateway = ExecutorGateway()
    gateway.patch_delay = 0.15
    gateway.failures = [KubernetesUnavailableError("slow outage")]
    result = executor(gateway, timeout_seconds=0.05, max_retries=2).execute(plan())
    assert result.status == "timeout"
    assert len(result.attempts) == 1
    assert result.attempts[0].status == "timeout"


def test_timeout_before_retry_is_classified_timeout() -> None:
    gateway = ExecutorGateway()
    gateway.failures = [KubernetesUnavailableError("quick outage")]
    result = executor(
        gateway, timeout_seconds=0.05, max_retries=2, retry_delay_seconds=1.0
    ).execute(plan())
    assert result.status == "timeout"
    assert len(result.attempts) == 1


def test_unavailable_gateway_raises_typed_error_for_all_methods() -> None:
    gateway = UnavailableGateway("cluster offline")
    with pytest.raises(KubernetesUnavailableError, match="cluster offline"):
        gateway.get_deployment("ns", "name")
    with pytest.raises(KubernetesUnavailableError):
        gateway.patch_deployment("ns", "name", {})
    with pytest.raises(KubernetesUnavailableError):
        gateway.list_replicasets("ns")
    with pytest.raises(KubernetesUnavailableError):
        gateway.list_pods("ns")
    with pytest.raises(KubernetesUnavailableError):
        gateway.list_services("ns")
    with pytest.raises(KubernetesUnavailableError):
        gateway.list_endpoints("ns")
    with pytest.raises(KubernetesUnavailableError):
        gateway.list_pvcs("ns")


def test_lazy_gateway_defers_connection_and_surfaces_unavailable() -> None:
    gateway = LazyKubernetesGateway(kubeconfig_path="/nonexistent/kubeconfig", context="none")
    with pytest.raises(KubernetesUnavailableError, match="unable to load Kubernetes configuration"):
        gateway.get_deployment("ns", "web")


def test_lazy_gateway_delegates_to_loaded_client(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = LazyKubernetesGateway()
    delegate = ExecutorGateway()
    monkeypatch.setattr(
        "agentic_sre.execution.k8s.KubernetesClientGateway.from_kubeconfig",
        classmethod(lambda cls, **kwargs: delegate),
    )
    assert gateway.get_deployment("agentic-sre-demo", "web")["metadata"]["name"] == "web"
    assert gateway.list_pods("agentic-sre-demo") == []
    assert gateway.list_replicasets("agentic-sre-demo") == delegate.replicasets
    assert gateway.list_services("agentic-sre-demo") == []
    assert gateway.list_endpoints("agentic-sre-demo") == []
    assert gateway.list_pvcs("agentic-sre-demo") == []
    assert gateway.patch_deployment("agentic-sre-demo", "web", {"spec": {"replicas": 1}})


def test_uid_drift_fails_closed_when_actual_uid_missing() -> None:
    gateway = ExecutorGateway()
    gateway.current["metadata"].pop("uid")
    result = executor(gateway).execute(plan(ActionType.RESTART_DEPLOYMENT, target_uid="uid-web"))
    assert result.status == "failed"
    assert result.error is not None
    assert "drift detected" in result.error
    assert gateway.patches == []


def test_update_resource_limits_rejects_missing_container() -> None:
    gateway = ExecutorGateway()
    parameters = {"container": "missing", "memory_limit": "256Mi", "cpu_limit": "500m"}
    result = executor(gateway).execute(
        plan(ActionType.UPDATE_RESOURCE_LIMITS, parameters=parameters)
    )
    assert result.status == "failed"
    assert result.error is not None
    assert "was not found" in result.error
    assert gateway.patches == []
