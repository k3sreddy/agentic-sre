from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "infrastructure" / "kubernetes" / "base"
DEMO = ROOT / "infrastructure" / "kubernetes" / "demo"
MONITORING = ROOT / "infrastructure" / "monitoring"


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


def test_helm_chart_renders_expected_secure_resources() -> None:
    chart = ROOT / "infrastructure" / "helm" / "agentic-sre"
    assert (chart / "Chart.yaml").exists()
    assert (chart / "values.yaml").exists()
    helm = shutil.which("helm")
    if helm is None:
        pytest.skip("helm CLI is not installed in this environment")
    result = subprocess.run(  # noqa: S603
        [helm, "lint", "--strict", str(chart)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    rendered = subprocess.run(  # noqa: S603
        [helm, "template", "agentic-sre", str(chart)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    docs = [doc for doc in yaml.safe_load_all(rendered) if isinstance(doc, dict)]
    kinds = {(doc["kind"], doc["metadata"]["name"]) for doc in docs}
    assert ("Namespace", "agentic-sre-system") in kinds
    assert ("Namespace", "agentic-sre-demo") in kinds
    assert ("Deployment", "agentic-sre-api") in kinds
    assert ("Role", "agentic-sre-executor") in kinds
    assert by_kind(docs, "ClusterRole") == []
    role = next(doc for doc in docs if doc["kind"] == "Role")
    assert all(set(rule["verbs"]) <= {"get", "list", "patch"} for rule in role["rules"])
    patch_rule = next(rule for rule in role["rules"] if "patch" in rule["verbs"])
    assert sorted(patch_rule["resourceNames"]) == ["crash-demo", "web"]
    for deployment in by_kind(docs, "Deployment"):
        for container in deployment["spec"]["template"]["spec"]["containers"]:
            security = container["securityContext"]
            assert security["readOnlyRootFilesystem"] is True
            assert security["allowPrivilegeEscalation"] is False
            assert "ALL" in security["capabilities"]["drop"]


def test_compose_optional_profiles_are_local_only() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert "ollama" in services
    assert "jenkins" in services
    for name in ("ollama", "jenkins"):
        assert name in services[name].get("profiles", [])
        ports = services[name].get("ports", [])
        assert ports, name
        assert all(str(port).startswith("127.0.0.1:") for port in ports), name
    assert "ollama" not in services["api"].get("depends_on", {})
    assert "jenkins" not in services["api"].get("depends_on", {})
    assert "ollama_models" in compose["volumes"]
    assert "jenkins_home" in compose["volumes"]


def test_terraform_configuration_targets_local_kind_only() -> None:
    tf_dir = ROOT / "infrastructure" / "terraform"
    for name in ("versions.tf", "providers.tf", "variables.tf", "main.tf", "outputs.tf"):
        assert (tf_dir / name).exists(), name
    variables = (tf_dir / "variables.tf").read_text(encoding="utf-8")
    assert 'default     = "kind-agentic-sre"' in variables
    assert "kind-agentic-sre" in (tf_dir / "variables.tf").read_text(encoding="utf-8")
    assert "kubernetes_namespace_v1" in (tf_dir / "main.tf").read_text(encoding="utf-8")
    assert "backend" not in (tf_dir / "versions.tf").read_text(encoding="utf-8")


def test_ansible_playbook_is_local_only_readiness_check() -> None:
    ansible_dir = ROOT / "automation" / "ansible"
    playbook = yaml.safe_load((ansible_dir / "site.yml").read_text(encoding="utf-8"))
    assert isinstance(playbook, list)
    assert playbook
    for play in playbook:
        assert play["hosts"] == "local"
        assert play.get("gather_facts") is False
    inventory = (ansible_dir / "inventory" / "hosts.ini").read_text(encoding="utf-8")
    assert "ansible_connection=local" in inventory
    assert "kind-agentic-sre" in (ansible_dir / "site.yml").read_text(encoding="utf-8")


def test_jenkins_casc_is_local_only_and_registers_the_pipeline() -> None:
    casc = yaml.safe_load((ROOT / "jenkins" / "casc.yaml").read_text(encoding="utf-8"))
    assert casc["unclassified"]["location"]["url"].startswith("http://127.0.0.1:8088")
    assert casc["jenkins"]["numExecutors"] == 2
    libraries = casc["unclassified"]["globalLibraries"]["libraries"]
    assert libraries[0]["retriever"]["modernSCM"]["scm"]["git"]["remote"].startswith("file://")
    jobs = casc["jobs"]
    assert len(jobs) == 1
    assert "agentic-sre-pipeline" in jobs[0]["script"]
    assert "Jenkinsfile" in jobs[0]["script"]
    dockerfile = (ROOT / "jenkins" / "Dockerfile").read_text(encoding="utf-8")
    assert "ALLOW_LOCAL_CHECKOUT=true" in dockerfile


def test_monitoring_profile_is_local_only_and_scrapes_api_metrics() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    grafana = services["grafana"]
    for name in ("prometheus", "grafana"):
        assert "monitoring" in services[name].get("profiles", []), name
        ports = services[name].get("ports", [])
        assert ports, name
        assert all(str(port).startswith("127.0.0.1:") for port in ports), name
    assert "prometheus_data" in compose["volumes"]
    assert "grafana_data" in compose["volumes"]
    assert grafana["depends_on"]["prometheus"]["condition"] == "service_healthy"
    assert "prometheus" not in (services["api"].get("depends_on") or {})
    assert "grafana" not in (services["api"].get("depends_on") or {})

    prom = yaml.safe_load((MONITORING / "prometheus.yml").read_text(encoding="utf-8"))
    assert prom["global"]["scrape_interval"] == "15s"
    by_job = {job["job_name"]: job for job in prom["scrape_configs"]}
    scrape = by_job["agentic-sre-api"]
    assert scrape["metrics_path"] == "/metrics"
    assert scrape["static_configs"][0]["targets"] == ["api:8000"]
    assert scrape["authorization"]["type"] == "Bearer"
    assert scrape["authorization"]["credentials_file"].startswith("/run/secrets/")
    # Local-only: no remote write/read or federation targets.
    assert "remote_write" not in prom
    assert "remote_read" not in prom
    assert "scrape_configs" in prom

    bearer = (MONITORING / "metrics-token").read_text(encoding="utf-8").strip()
    assert bearer == "local-dev-viewer-token"

    datasource = yaml.safe_load(
        (MONITORING / "grafana" / "provisioning" / "datasources" / "datasource.yml").read_text(
            encoding="utf-8"
        )
    )
    ds = datasource["datasources"][0]
    assert ds["type"] == "prometheus"
    assert ds["url"] == "http://prometheus:9090"

    provider = yaml.safe_load(
        (MONITORING / "grafana" / "provisioning" / "dashboards" / "dashboards.yml").read_text(
            encoding="utf-8"
        )
    )
    assert provider["providers"][0]["type"] == "file"
    assert provider["providers"][0]["options"]["path"] == "/var/lib/grafana/dashboards"

    dashboard = json.loads(
        (MONITORING / "grafana" / "dashboards" / "agentic-sre-overview.json").read_text(
            encoding="utf-8"
        )
    )
    assert dashboard["title"] == "Agentic SRE — Local overview"
    assert dashboard["panels"]
    exprs = " ".join(
        target.get("expr", "")
        for panel in dashboard["panels"]
        for target in panel.get("targets", [])
    )
    assert "agentic_sre_audit_chain_valid" in exprs
    assert "agentic_sre_http_requests_total" in exprs


def test_monitoring_alerting_and_exporters_are_local_only() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]

    # Alertmanager and the exporters are optional-profile, loopback/local-only.
    for name in ("alertmanager", "node-exporter", "postgres-exporter", "redis-exporter"):
        assert "monitoring" in services[name].get("profiles", []), name
    for name in ("alertmanager", "node-exporter"):
        ports = services[name].get("ports", [])
        assert ports, name
        assert all(str(port).startswith("127.0.0.1:") for port in ports), name
    # Exporters bind no host ports at all: Prometheus reaches them internally.
    for name in ("postgres-exporter", "redis-exporter"):
        assert not services[name].get("ports"), name
    assert "alertmanager_data" in compose["volumes"]
    # Prometheus waits for a healthy Alertmanager; Grafana is not a dependency
    # of the API, and the API does not depend on the monitoring profile.
    assert services["prometheus"]["depends_on"]["alertmanager"]["condition"] == "service_healthy"
    for name in ("prometheus", "grafana", "alertmanager"):
        assert name not in (services["api"].get("depends_on") or {}), name

    prom = yaml.safe_load((MONITORING / "prometheus.yml").read_text(encoding="utf-8"))
    assert prom["rule_files"] == ["/etc/prometheus/rules.yml"]
    assert prom["alerting"]["alertmanagers"][0]["static_configs"][0]["targets"] == [
        "alertmanager:9093"
    ]
    jobs = {job["job_name"] for job in prom["scrape_configs"]}
    assert jobs == {
        "agentic-sre-api",
        "alertmanager",
        "node-exporter",
        "postgres-exporter",
        "redis-exporter",
    }
    # Local-only: no remote write/read or federation anywhere in the config.
    assert "remote_write" not in prom
    assert "remote_read" not in prom

    rules = yaml.safe_load((MONITORING / "rules.yml").read_text(encoding="utf-8"))
    groups = {group["name"]: group["rules"] for group in rules["groups"]}
    assert set(groups) == {"agentic-sre-api", "agentic-sre-infra"}
    alerts = {
        rule["alert"]: rule
        for group_rules in groups.values()
        for rule in group_rules
        if "alert" in rule
    }
    assert {
        "AgenticSREApiTargetDown",
        "AgenticSREApiHighErrorRate",
        "AgenticSREAuditChainInvalid",
        "AgenticSREMonitoringTargetDown",
        "AgenticSRERedisDown",
        "AgenticSREHighNodeMemory",
    } <= set(alerts)
    for name, rule in alerts.items():
        assert rule["for"], name
        assert rule["labels"]["severity"] in {"critical", "warning"}, name
        assert rule["annotations"].get("summary"), name
        # No external notification hints inside rule annotations.
        assert "http://" not in json.dumps(rule["annotations"]), name
        assert "https://" not in json.dumps(rule["annotations"]), name

    alertmanager = yaml.safe_load((MONITORING / "alertmanager.yml").read_text(encoding="utf-8"))
    receivers = {receiver["name"] for receiver in alertmanager["receivers"]}
    assert receivers == {"local-null"}
    assert alertmanager["route"]["receiver"] == "local-null"
    # A "null" receiver holds no integrations: no email, webhook, Slack, etc.
    # anywhere in the effective config, so no alert can leave this machine by
    # default (the header comment only documents how an operator could opt in).
    raw_am = "\n".join(
        line
        for line in (MONITORING / "alertmanager.yml").read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    for forbidden in ("webhook_configs", "email_configs", "slack_configs", "pagerduty_configs"):
        assert forbidden not in raw_am
    assert "http://" not in raw_am
    assert "https://" not in raw_am

    infra_dashboard = json.loads(
        (MONITORING / "grafana" / "dashboards" / "agentic-sre-infrastructure.json").read_text(
            encoding="utf-8"
        )
    )
    assert infra_dashboard["title"] == "Agentic SRE — Infrastructure & alerts"
    assert len(infra_dashboard["panels"]) >= 6
    infra_exprs = " ".join(
        target.get("expr", "")
        for panel in infra_dashboard["panels"]
        for target in panel.get("targets", [])
    )
    for expected in ("ALERTS", "node_memory_MemAvailable_bytes", "redis_up", "up"):
        assert expected in infra_exprs, expected
