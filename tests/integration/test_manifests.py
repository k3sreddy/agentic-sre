from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "infrastructure" / "kubernetes" / "base"
DEMO = ROOT / "infrastructure" / "kubernetes" / "demo"


def load_documents(*paths: Path) -> list[dict[str, Any]]:
    documents: list[dict[str, Any]] = []
    for path in paths:
        for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
            if isinstance(doc, dict):
                documents.append(doc)
    return documents


def kubernetes_docs() -> list[dict[str, Any]]:
    files = sorted(BASE.glob("*.yaml")) + sorted(DEMO.glob("*.yaml"))
    assert files, "expected Kubernetes manifests"
    return load_documents(*files)


def by_kind(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [doc for doc in docs if doc.get("kind") == kind]


def test_manifests_define_expected_namespaces_services_and_workloads() -> None:
    docs = kubernetes_docs()
    namespaces = {doc["metadata"]["name"] for doc in by_kind(docs, "Namespace")}
    assert {"agentic-sre-system", "agentic-sre-demo"} <= namespaces
    service_accounts = {doc["metadata"]["name"] for doc in by_kind(docs, "ServiceAccount")}
    assert {"agentic-sre-executor", "agentic-sre-api"} <= service_accounts
    for namespace in by_kind(docs, "Namespace"):
        assert namespace["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"
    deployments = {doc["metadata"]["name"]: doc for doc in by_kind(docs, "Deployment")}
    assert {"web", "crash-demo", "agentic-sre-api"} <= set(deployments)
    assert deployments["web"]["metadata"]["namespace"] == "agentic-sre-demo"
    assert deployments["crash-demo"]["metadata"]["namespace"] == "agentic-sre-demo"
    assert deployments["agentic-sre-api"]["metadata"]["namespace"] == "agentic-sre-system"


def test_rbac_is_namespace_scoped_and_least_privilege() -> None:
    docs = kubernetes_docs()
    assert by_kind(docs, "ClusterRole") == []
    assert by_kind(docs, "ClusterRoleBinding") == []
    roles = by_kind(docs, "Role")
    assert len(roles) == 1
    role = roles[0]
    assert role["metadata"]["name"] == "agentic-sre-executor"
    assert role["metadata"]["namespace"] == "agentic-sre-demo"
    allowed_verbs = {"get", "list", "patch"}
    allowed_resources = {
        "deployments",
        "replicasets",
        "pods",
        "services",
        "endpoints",
        "persistentvolumeclaims",
    }
    allowed_groups = {"", "apps"}
    for rule in role["rules"]:
        assert set(rule["verbs"]) <= allowed_verbs, rule
        assert set(rule["resources"]) <= allowed_resources, rule
        assert set(rule["apiGroups"]) <= allowed_groups, rule
        assert not any(resource.startswith("*") for resource in rule["resources"])
        for forbidden in ("secrets", "configmaps", "pods/exec", "pods/attach", "nodes", "*"):
            assert forbidden not in rule["resources"], rule
        for forbidden_verb in ("delete", "deletecollection", "create", "update", "*"):
            assert forbidden_verb not in rule["verbs"], rule
    patch_rules = [rule for rule in role["rules"] if "patch" in rule["verbs"]]
    assert len(patch_rules) == 1
    assert patch_rules[0]["resources"] == ["deployments"]
    assert patch_rules[0]["apiGroups"] == ["apps"]
    assert sorted(patch_rules[0]["resourceNames"]) == ["crash-demo", "web"]


def test_role_bindings_reference_only_platform_service_accounts() -> None:
    docs = kubernetes_docs()
    bindings = by_kind(docs, "RoleBinding")
    assert len(bindings) == 2
    for binding in bindings:
        assert binding["roleRef"]["kind"] == "Role"
        assert binding["roleRef"]["name"] == "agentic-sre-executor"
        assert binding["metadata"]["namespace"] == "agentic-sre-demo"
        for subject in binding["subjects"]:
            assert subject["kind"] == "ServiceAccount"
            assert subject["name"] in {"agentic-sre-executor", "agentic-sre-api"}
    subjects = {
        (b["metadata"]["name"], b["subjects"][0]["name"], b["subjects"][0]["namespace"])
        for b in bindings
    }
    assert (
        "agentic-sre-api-executor",
        "agentic-sre-api",
        "agentic-sre-system",
    ) in subjects


def test_workload_security_contexts_harden_all_containers() -> None:
    docs = kubernetes_docs()
    for deployment in by_kind(docs, "Deployment"):
        pod_spec = deployment["spec"]["template"]["spec"]
        if deployment["metadata"]["name"] in {"web", "crash-demo"}:
            assert pod_spec.get("automountServiceAccountToken") is False
        pod_context = pod_spec.get("securityContext", {})
        if deployment["metadata"]["name"] == "agentic-sre-api":
            assert pod_context["runAsNonRoot"] is True
            assert pod_context["seccompProfile"]["type"] == "RuntimeDefault"
        for container in pod_spec["containers"]:
            assert container.get("resources", {}).get("limits"), deployment["metadata"]["name"]
            assert container.get("resources", {}).get("requests"), deployment["metadata"]["name"]
            security = container.get("securityContext", {})
            assert security.get("allowPrivilegeEscalation") is False
            assert security.get("readOnlyRootFilesystem") is True
            assert "ALL" in security.get("capabilities", {}).get("drop", [])
            assert "privileged" not in container
            for volume in pod_spec.get("volumes", []):
                assert "hostPath" not in volume
            assert not pod_spec.get("hostNetwork", False)
            assert not pod_spec.get("hostPID", False)


def test_api_manifest_configures_persistence_probes_and_service_account() -> None:
    docs = kubernetes_docs()
    deployment = next(
        d for d in by_kind(docs, "Deployment") if d["metadata"]["name"] == "agentic-sre-api"
    )
    pod_spec = deployment["spec"]["template"]["spec"]
    assert deployment["spec"]["strategy"]["type"] == "Recreate"
    assert pod_spec["serviceAccountName"] == "agentic-sre-api"
    volumes = {v["name"]: v for v in pod_spec["volumes"]}
    assert "persistentVolumeClaim" in volumes["data"]
    container = pod_spec["containers"][0]
    assert "startupProbe" in container
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    mounts = {m["mountPath"]: m["name"] for m in container["volumeMounts"]}
    assert mounts["/data"] == "data"
    assert mounts["/tmp"] == "tmp"  # noqa: S108
    assert container["readinessProbe"]["httpGet"]["path"] == "/health/ready"
    assert container["livenessProbe"]["httpGet"]["path"] == "/health/live"
    assert {"configMapRef": {"name": "agentic-sre-config"}} in container["envFrom"]
    config = next(
        d for d in by_kind(docs, "ConfigMap") if d["metadata"]["name"] == "agentic-sre-config"
    )
    assert config["data"]["AGENTIC_SRE_DATABASE_URL"].startswith("sqlite:////data/")
    assert config["data"]["AGENTIC_SRE_ALLOWED_NAMESPACES"] == "agentic-sre-demo"
    pvc = next(
        d
        for d in by_kind(docs, "PersistentVolumeClaim")
        if d["metadata"]["name"] == "agentic-sre-data"
    )
    assert pvc["spec"]["accessModes"] == ["ReadWriteOnce"]
    service = next(
        d for d in by_kind(docs, "Service") if d["metadata"]["name"] == "agentic-sre-api"
    )
    assert service["spec"]["ports"][0]["targetPort"] == 8000


def test_demo_workloads_are_synthetic_and_match_service() -> None:
    docs = kubernetes_docs()
    deployments = {d["metadata"]["name"]: d for d in by_kind(docs, "Deployment")}
    web_container = deployments["web"]["spec"]["template"]["spec"]["containers"][0]
    assert web_container["image"].startswith("nginxinc/nginx-unprivileged:")
    assert web_container["ports"][0]["containerPort"] == 8080
    service = next(d for d in by_kind(docs, "Service") if d["metadata"]["name"] == "web")
    assert service["spec"]["selector"] == {"app": "web"}
    assert service["spec"]["ports"][0]["targetPort"] == 8080
    crash = deployments["crash-demo"]["spec"]["template"]["spec"]["containers"][0]
    assert "exit 1" in " ".join(crash["command"])


def test_docker_compose_defines_healthy_postgres_redis_and_migrating_api() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert {"postgres", "redis", "api"} <= set(services)
    assert services["postgres"]["image"].startswith("postgres:16")
    assert "pg_isready" in " ".join(services["postgres"]["healthcheck"]["test"])
    assert services["redis"]["image"].startswith("redis:7")
    assert services["redis"]["healthcheck"]["test"] == ["CMD", "redis-cli", "ping"]

    api = services["api"]
    assert api["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert api["depends_on"]["redis"]["condition"] == "service_healthy"
    command = api["command"][-1]
    assert "agentic_sre.persistence.migrate upgrade" in command
    assert "agentic_sre.api.main" in command
    env = api["environment"]
    assert env["AGENTIC_SRE_DATABASE_URL"].startswith("postgresql+psycopg://")
    assert env["AGENTIC_SRE_REDIS_URL"].startswith("redis://")
    assert env["AGENTIC_SRE_AUTO_CREATE_SCHEMA"] == "false"
    assert env["AGENTIC_SRE_ALLOWED_NAMESPACES"] == "agentic-sre-demo"
    assert api["read_only"] is True
    assert "ALL" in api["cap_drop"]
    assert "no-new-privileges:true" in api["security_opt"]
    assert api["user"] == "10001:10001"
    assert api["healthcheck"]["test"]
    host_ports = list(api["ports"])
    assert all(str(p).startswith("127.0.0.1:") for p in host_ports)


def test_dockerfile_runs_as_non_root_with_healthcheck() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001:10001" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/health/live" in dockerfile
    assert 'CMD ["python", "-m", "agentic_sre.api.main"]' in dockerfile


def test_no_manifest_uses_destructive_or_host_access_fields() -> None:
    for path in list(BASE.glob("*.yaml")) + list(DEMO.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        for forbidden in (
            "hostPath:",
            "privileged: true",
            "hostNetwork: true",
            "hostPID: true",
            "cluster-admin",
        ):
            assert forbidden not in text, f"{forbidden} found in {path.name}"
