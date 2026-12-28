"""Read/write Kubernetes gateway used by the executor and recovery verifier."""

from __future__ import annotations

import os
import threading
from typing import Any, NoReturn, Protocol


class K8sError(Exception):
    """Base error for Kubernetes gateway failures."""


class KubernetesUnavailableError(K8sError):
    """The Kubernetes API could not be reached or the client is not configured."""


class KubernetesActionError(K8sError):
    """A Kubernetes API operation was rejected or failed."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class KubernetesGateway(Protocol):
    """Typed, minimal Kubernetes API surface used by Agentic SRE."""

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]: ...

    def patch_deployment(
        self, namespace: str, name: str, patch: dict[str, Any]
    ) -> dict[str, Any]: ...

    def list_replicasets(
        self, namespace: str, label_selector: str = ""
    ) -> list[dict[str, Any]]: ...

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]: ...

    def list_services(self, namespace: str) -> list[dict[str, Any]]: ...

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]: ...

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]: ...


class UnavailableGateway:
    """Gateway used when no Kubernetes client is configured."""

    def __init__(self, reason: str = "Kubernetes API client is not configured") -> None:
        self.reason = reason

    def _fail(self) -> NoReturn:
        raise KubernetesUnavailableError(self.reason)

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        return self._fail()

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        return self._fail()

    def list_replicasets(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        return self._fail()

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        return self._fail()

    def list_services(self, namespace: str) -> list[dict[str, Any]]:
        return self._fail()

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        return self._fail()

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        return self._fail()


class KubernetesClientGateway:
    """Gateway backed by the official Kubernetes Python client."""

    def __init__(
        self, apps_api: Any, core_api: Any, api_client: Any, request_timeout: float = 10.0
    ) -> None:
        self._apps = apps_api
        self._core = core_api
        self._api_client = api_client
        self._timeout = request_timeout

    @classmethod
    def from_kubeconfig(
        cls, kubeconfig_path: str = "", context: str = "", request_timeout: float = 10.0
    ) -> KubernetesClientGateway:
        """Build a gateway from in-cluster config or a kubeconfig file/context."""

        from kubernetes import client, config

        try:
            if os.environ.get("KUBERNETES_SERVICE_HOST"):
                config.load_incluster_config()
            else:
                config.load_kube_config(
                    config_file=kubeconfig_path or None,
                    context=context or None,
                )
            api_client = client.ApiClient()
            return cls(
                apps_api=client.AppsV1Api(api_client),
                core_api=client.CoreV1Api(api_client),
                api_client=api_client,
                request_timeout=request_timeout,
            )
        except Exception as exc:  # pragma: no cover - relies on host kubeconfig
            raise KubernetesUnavailableError(
                f"unable to load Kubernetes configuration: {type(exc).__name__}: {exc}"
            ) from exc

    def _serialize(self, obj: Any) -> Any:
        return self._api_client.sanitize_for_serialization(obj)

    def _call(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        from kubernetes.client.rest import ApiException

        try:
            return fn(*args, _request_timeout=self._timeout, **kwargs)
        except ApiException as exc:
            status = getattr(exc, "status", None) or 0
            reason = getattr(exc, "reason", "") or ""
            if status >= 500 or status == 429:
                raise KubernetesUnavailableError(
                    f"Kubernetes API error (HTTP {status}): {reason}"
                ) from exc
            raise KubernetesActionError(
                f"Kubernetes API rejected request (HTTP {status}): {reason}",
                retryable=False,
            ) from exc
        except Exception as exc:
            raise KubernetesUnavailableError(
                f"Kubernetes API request failed: {type(exc).__name__}"
            ) from exc

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        obj = self._call(self._apps.read_namespaced_deployment, name, namespace)
        return dict(self._serialize(obj))

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        obj = self._call(
            self._apps.patch_namespaced_deployment,
            name,
            namespace,
            body=patch,
        )
        return dict(self._serialize(obj))

    def list_replicasets(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        result = self._call(
            self._apps.list_namespaced_replica_set,
            namespace,
            label_selector=label_selector or None,
        )
        return [dict(item) for item in self._serialize(result.items)]

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        result = self._call(
            self._core.list_namespaced_pod,
            namespace,
            label_selector=label_selector or None,
        )
        return [dict(item) for item in self._serialize(result.items)]

    def list_services(self, namespace: str) -> list[dict[str, Any]]:
        result = self._call(self._core.list_namespaced_service, namespace)
        return [dict(item) for item in self._serialize(result.items)]

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        result = self._call(self._core.list_namespaced_endpoints, namespace)
        return [dict(item) for item in self._serialize(result.items)]

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        result = self._call(self._core.list_namespaced_persistent_volume_claim, namespace)
        return [dict(item) for item in self._serialize(result.items)]


class LazyKubernetesGateway:
    """Defers Kubernetes client creation until the first API call."""

    def __init__(
        self, kubeconfig_path: str = "", context: str = "", request_timeout: float = 10.0
    ) -> None:
        self._kubeconfig_path = kubeconfig_path
        self._context = context
        self._request_timeout = request_timeout
        self._delegate: KubernetesClientGateway | None = None
        self._lock = threading.Lock()

    def _get(self) -> KubernetesClientGateway:
        if self._delegate is None:
            with self._lock:
                if self._delegate is None:
                    self._delegate = KubernetesClientGateway.from_kubeconfig(
                        kubeconfig_path=self._kubeconfig_path,
                        context=self._context,
                        request_timeout=self._request_timeout,
                    )
        return self._delegate

    def get_deployment(self, namespace: str, name: str) -> dict[str, Any]:
        return self._get().get_deployment(namespace, name)

    def patch_deployment(self, namespace: str, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        return self._get().patch_deployment(namespace, name, patch)

    def list_replicasets(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        return self._get().list_replicasets(namespace, label_selector)

    def list_pods(self, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        return self._get().list_pods(namespace, label_selector)

    def list_services(self, namespace: str) -> list[dict[str, Any]]:
        return self._get().list_services(namespace)

    def list_endpoints(self, namespace: str) -> list[dict[str, Any]]:
        return self._get().list_endpoints(namespace)

    def list_pvcs(self, namespace: str) -> list[dict[str, Any]]:
        return self._get().list_pvcs(namespace)
