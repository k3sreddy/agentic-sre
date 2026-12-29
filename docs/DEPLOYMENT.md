# Deployment and Local Operations

All commands in this document are local-only. They use the isolated kind cluster
`agentic-sre` (context `kind-agentic-sre`), loopback-published Docker Compose ports and
synthetic workloads. No production infrastructure, remote clusters or `ai-autonomy-demo`
are referenced or modified.

## 1. Docker Compose stack

Verified with Docker Compose v5.3.0 and Docker 29.10.2 on macOS arm64.

```bash
docker compose config --quiet
docker compose up --build -d
docker compose ps
curl -sS http://127.0.0.1:8000/health/ready
docker compose logs api
docker compose down
```

Observed on 2026-12-27 after a clean image rebuild:

- `docker compose config --quiet` exited 0.
- `agentic-sre-postgres-1` (`postgres:16-alpine`, host `127.0.0.1:55432->5432`) and
  `agentic-sre-redis-1` (`redis:7-alpine`, host `127.0.0.1:56379->6379`) reported healthy.
- `agentic-sre-api-1` (`agentic-sre-api:local`, host `127.0.0.1:8000->8000`) started only
  after both dependencies were healthy, ran
  `python -m agentic_sre.persistence.migrate upgrade`, then started
  `python -m agentic_sre.api.main`.
- Migration log on first startup: `applied: 0001_initial, 0002_audit_append_only`.
  On subsequent startups: `applied: none (up to date)`.
- Readiness returned:
  `{"status":"ok","service":"agentic-sre-api","version":"0.1.0","checks":{"application":"ok","database":"ok","redis":"ok"}}`.
- Container safeguards: user `10001:10001`, read-only root filesystem, all capabilities
  dropped, `no-new-privileges:true`, loopback-only published ports, healthcheck on
  `/health/live`.

Compose configuration highlights (`docker-compose.yml`):

| Setting | Value |
|---|---|
| API database | `postgresql+psycopg://...@postgres:5432/agentic_sre` |
| API cache/readiness | `redis://redis:6379/0` |
| Schema creation | `AGENTIC_SRE_AUTO_CREATE_SCHEMA=false` (migrations own schema) |
| LLM provider | `ollama` at `http://ollama:11434` (override `AGENTIC_SRE_OLLAMA_BASE_URL`, e.g. `http://host.docker.internal:11434` for a host daemon); falls back to deterministic investigation output when unavailable |
| Optional local profiles | `ollama` (`127.0.0.1:11434`, model server), `jenkins` (`127.0.0.1:8088`, local CI sandbox) and `monitoring` (`127.0.0.1:9090` Prometheus + `127.0.0.1:3000` Grafana + `127.0.0.1:9093` Alertmanager + `127.0.0.1:9100` node exporter + Compose-network Postgres/Redis exporters) |
| Allowed namespace | `agentic-sre-demo` |
| Auth | built-in development bearer tokens (local only; not production) |

## 2. Local kind cluster (`agentic-sre`)

`scripts/run_kind_demo.sh` is the reproducible entrypoint. It creates the cluster if it
does not exist, loads the synthetic-workload and API images, applies the manifests,
waits for rollouts, checks in-cluster readiness and runs `demonstration.py`.

```bash
bash scripts/run_kind_demo.sh
```

Entrypoints in use:

- Cluster: `agentic-sre`; kubectl context: `kind-agentic-sre`.
- Manifests: `infrastructure/kubernetes/base/{namespace,rbac,api}.yaml` and
  `infrastructure/kubernetes/demo/workloads.yaml`. The same resources are packaged as a Helm chart
  at `infrastructure/helm/agentic-sre/` (verified 2026-12-29; see §5).
- Namespaces: `agentic-sre-system` (API, ConfigMap, PVC, ServiceAccount `agentic-sre-api`)
  and `agentic-sre-demo` (ServiceAccount `agentic-sre-executor`, Role/RoleBinding, synthetic
  workloads `web` and `crash-demo`).
- Persistent storage: PVC `agentic-sre-data` (1Gi, `ReadWriteOnce`) mounted at `/data`
  storing SQLite at `/data/agentic-sre.db`. Deployment uses `Recreate` strategy to avoid
  two pods writing to the RWO volume.
- API image: `agentic-sre-api:local`, loaded into kind with
  `docker save ... | docker exec -i agentic-sre-control-plane ctr --namespace=k8s.io images import -`
  when `kind load docker-image` is rejected by the local Docker containerd store.
- Health verification inside the cluster:
  `kubectl --context kind-agentic-sre -n agentic-sre-system exec deploy/agentic-sre-api -- python -c '...urlopen("http://127.0.0.1:8000/health/ready")...'`
  returned `{"status":"ok",...,"checks":{"application":"ok","database":"ok"}}`.

### RBAC verification (observed)

Tested with `kubectl --context kind-agentic-sre auth can-i ... --as=...` for both the
standalone executor ServiceAccount (`system:serviceaccount:agentic-sre-demo:agentic-sre-executor`)
and the API ServiceAccount bound in the demo namespace
(`system:serviceaccount:agentic-sre-system:agentic-sre-api`):

| Request | Result |
|---|---|
| `patch deployments -n agentic-sre-demo` | yes |
| `get pods -n agentic-sre-demo` | yes |
| `list services -n agentic-sre-demo` | yes |
| `get secrets -n agentic-sre-demo` | no |
| `delete deployments -n agentic-sre-demo` | no |
| `create pods -n agentic-sre-demo` | no |
| `get pods -n agentic-sre-system` | no |
| `get nodes` | no |
| `patch deployments -n default` | no |

Only one namespace-scoped `Role` exists (`agentic-sre-executor` in `agentic-sre-demo`);
there are no `ClusterRole` or `ClusterRoleBinding` objects in the manifests.

### Cluster hardening checks

- All containers set `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`,
  `readOnlyRootFilesystem: true` and resource requests/limits.
- API and demo pod specs set `runAsNonRoot: true` and `seccompProfile: RuntimeDefault`;
  `hostNetwork`, `hostPID`, `hostPath` and `privileged` are not used.
- `trivy config --severity HIGH,CRITICAL infrastructure` reported 0 failures after adding
  `readOnlyRootFilesystem` and emptyDir mounts to the demo workloads and moving the local
  dev-token flag out of the ConfigMap.

## 3. Jenkins pipeline and local Jenkins sandbox

`Jenkinsfile` plus `jenkins/shared-library/vars/{runPythonQualityChecks,buildAndScanImage}.groovy`
define the CI stages (Python quality checks, image build/scan, manifest validation).

Static validation remains available:

```bash
.venv/bin/python scripts/validate_jenkinsfile.py
# Jenkinsfile validation passed: Jenkinsfile
```

### Local-only execution

A loopback Jenkins controller can execute the real pipeline without a host install:

```bash
# Build the local image (pinned plugins + scanners + shared-library snapshot) and start it
docker compose --profile jenkins up --build -d jenkins
# or: make jenkins-up

# Local CasC creates the job `agentic-sre-pipeline`, which checks out /source and runs Jenkinsfile
# UI/API: http://127.0.0.1:8088  (admin password from JENKINS_ADMIN_PASSWORD, local default in Compose)
```

Local sandbox details (`jenkins/Dockerfile`, `jenkins/casc.yaml`):

- `agentic-sre-jenkins:local` is based on `jenkins/jenkins:lts` with `workflow-aggregator`, `git`,
  `pipeline-model-definition`, `configuration-as-code`, `job-dsl`, `timestamper`, `ws-cleanup`,
  Poetry + export plugin, Python 3.13, Docker CLI, and pinned `semgrep`, `pip-audit`, `gitleaks`
  8.30.1, `trivy` 0.77.0 and `kubeconform` 0.8.0.
- The shared library is snapshotted into `/opt/shared-library` at image build time. JCasC registers
  it as a global library and creates `agentic-sre-pipeline` with SCM `file:///source` at
  `/opt/shared-library`; `/source` is a read-only bind of this repository.
- `hudson.plugins.git.GitSCM.ALLOW_LOCAL_CHECKOUT=true` is enabled only for this local sandbox.
- The host Docker socket is mounted for image build and `trivy image`; the container is published on
  `127.0.0.1:8088` only. It is a local demonstration/verification controller, not a production CI
  service; the default admin password in Compose is for loopback-only use.
- The job checks out Git commits from `/source`. Uncommitted working-tree changes are not visible
  to a normal job run unless they are committed or a local snapshot repository is mounted; the
  2026-12-29 verification mounted a temporary snapshot of the working tree at `/source` so the
  pipeline exercised the current uncommitted changes without creating a commit in this repository.

Observed in the 2026-12-29 local verification: the controller started with JCasC, the shared
library resolved, and the pipeline ran the repository `Jenkinsfile`; stage outcomes and build
results are recorded in [`TEST_RESULTS.md`](TEST_RESULTS.md). Limitations: the local sandbox uses
the host Docker socket and a loopback-only admin password; it is not hardened for shared or
production use, and the optional Kind integration stage remains opt-in
(`RUN_KIND_INTEGRATION=false` by default).

## 4. Cleanup

```bash
docker compose down
# Only if you explicitly want to remove the isolated demo cluster:
# kind delete cluster --name agentic-sre
```

Optional profiles keep their own named volumes; `docker compose down` preserves them. Do not use
`down -v` unless you explicitly intend to destroy local data. Do not delete or modify the unrelated
`ai-autonomy-demo` cluster.

## 5. Helm chart (local-only)

`infrastructure/helm/agentic-sre/` mirrors the Kubernetes base manifests (namespaces, ServiceAccounts,
least-privilege Role/RoleBinding, ConfigMap, PVC, API Deployment/Service and demo workloads). There
is no ClusterRole or Cloud resource. Verified 2026-12-29:

```bash
helm lint --strict infrastructure/helm/agentic-sre    # 0 failures, 1 informational icon
helm template agentic-sre infrastructure/helm/agentic-sre >/dev/null
kubectl apply --dry-run=client -f <(helm template agentic-sre infrastructure/helm/agentic-sre)
make helm-lint
```

Rendered resources: 14 (2 namespaces, RBAC objects, ConfigMap, PVC, API Deployment/Service,
demo workloads). A server-side dry-run/install against the pre-existing kind namespaces fails only
because those live namespaces lack Helm ownership metadata/labels; use `helm template`/client
dry-run, adopt the namespaces, or install into a fresh cluster. Do not delete or recreate existing
namespaces just to satisfy Helm ownership locally.

## 6. Terraform (local-only kind namespaces)

`infrastructure/terraform/` uses `hashicorp/kubernetes` with `config_context = "kind-agentic-sre"`
and manages only the two local namespaces with PodSecurity `restricted` labels. No cloud provider,
remote backend or production resource is configured; state is local and git-ignored.

```bash
cd infrastructure/terraform
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan
# observed 2026-12-29 after importing the existing namespaces and applying: No changes
```

Use only against the `kind-agentic-sre` context; never run `terraform destroy` without explicit
approval, and do not point it at `ai-autonomy-demo` or any other cluster.

## 7. Ansible (read-only local readiness)

`automation/ansible/site.yml` runs against a loopback-only inventory (`localhost`,
`ansible_connection=local`) and performs read-only checks: Docker, Compose services, PostgreSQL
`pg_isready`, Redis `PING`, API readiness payload, `kind-agentic-sre` context and node Ready, Helm
lint and Terraform formatting.

```bash
cd automation/ansible
ansible-playbook -i inventory/hosts.ini site.yml --syntax-check
ansible-playbook -i inventory/hosts.ini site.yml
# observed 2026-12-29: ok=14 changed=0 failed=0
```

## 8. Ollama (optional containerised model server)

No host Ollama binary is installed; the optional Compose profile provides a local model server:

```bash
docker compose --profile ollama up -d ollama
docker compose exec ollama ollama pull llama3.2:1b
curl -sS http://127.0.0.1:11434/api/tags
```

The Compose API defaults to `AGENTIC_SRE_OLLAMA_BASE_URL=http://ollama:11434`, model
`llama3.2:1b`, `AGENTIC_SRE_OLLAMA_NUM_THREADS=2` (matching the 2-CPU Ollama container quota) and a
300-second/0-retry LLM budget for CPU-only local inference. Observed 2026-12-29: live
`/api/v1/incidents/{id}/investigate` calls returned `status: completed`, `provider: ollama`,
`model_name: llama3.2:1b`, `success: true`, valid citations and confidence `0.9` (87.36 s via host
API and 49.30 s via Compose API). Without the profile, provider unavailability still falls back to
the deterministic baseline.

## 9. Prometheus + Grafana + Alertmanager (optional local monitoring)

The optional `monitoring` Compose profile starts a full local observability stack that observes
the running API: Prometheus, Grafana, Alertmanager, a node exporter and Postgres/Redis exporters.
Everything is loopback-only (or Compose-network-only) and local-storage; there are no external
scrape targets, no `remote_write`/`remote_read` and no federation.

```bash
docker compose --profile monitoring up -d      # or: make monitoring-up
docker compose ps                              # prometheus + grafana + alertmanager healthy
curl -sS http://127.0.0.1:9090/-/healthy
curl -sS 'http://127.0.0.1:9090/api/v1/query?query=up'
curl -sS http://127.0.0.1:9093/api/v2/alerts
curl -sS http://127.0.0.1:3000/api/health
# Grafana UI:      http://127.0.0.1:3000 (admin / local-grafana-admin-password by default)
# Alertmanager UI: http://127.0.0.1:9093
# node exporter:   http://127.0.0.1:9100/metrics
```

Assets (`infrastructure/monitoring/`):

- `prometheus.yml` — five scrape jobs: `agentic-sre-api` against `api:8000/metrics` (local dev
  bearer token from `metrics-token`, because `/metrics` is behind a read role), plus
  `alertmanager`, `node-exporter`, `postgres-exporter` and `redis-exporter` over the Compose
  network. 15 s scrape/evaluation interval, 7 d local retention, alerting to `alertmanager:9093`.
- `rules.yml` — six alert rules in two groups: API target down (critical), API 5xx rate > 5 %
  (warning), audit chain invalid (critical), monitoring target down (warning), Redis down
  (critical) and node memory available < 10 % (warning).
- `alertmanager.yml` — routes every alert to a local **`local-null` receiver** (a receiver with
  no integrations): alerts are stored and visible in the Alertmanager UI/API but no notification
  is sent anywhere. Adding a real receiver (webhook/email/Slack) is an explicit operator change.
- `grafana/provisioning/datasources/datasource.yml` — provisioned `Prometheus` datasource at
  `http://prometheus:9090`.
- `grafana/provisioning/dashboards/dashboards.yml` plus two file-provisioned dashboards:
  `agentic-sre-overview.json` (`Agentic SRE — Local overview`: target health, audit-chain gauge,
  HTTP rate/duration, policy/approval/execution/LLM/prompt-injection/recovery) and
  `agentic-sre-infrastructure.json` (`Agentic SRE — Infrastructure & alerts`: firing alerts,
  all scrape targets, Docker VM CPU/memory, PostgreSQL activity, Redis health, alert states,
  scrape durations).

Observed 2026-12-29 (full stack running):

- `docker compose ps`: `prometheus`, `grafana` and `alertmanager` healthy; `node-exporter`,
  `postgres-exporter` and `redis-exporter` running; `prometheus_data`/`grafana_data`/
  `alertmanager_data` named volumes created.
- Prometheus `/api/v1/targets`: all five jobs reported `health=up` with no `lastError`.
- Prometheus `/api/v1/rules`: both groups loaded, all six rules `inactive` (healthy state).
- Prometheus queries: `up` → 5 series all `1`; `redis_up` → `1`; `pg_up` → `1`;
  `node_memory_MemAvailable_bytes` → a sample; `agentic_sre_http_requests_total` → 6 series
  with `method`/`path`/`status` labels.
- **End-to-end alert exercise:** `docker compose stop api` → `AgenticSREApiTargetDown` went
  `pending` (for: 1m) then `firing` in Prometheus, the alert appeared in the Alertmanager API
  (`/api/v2/alerts`, state `active`), and after `docker compose start api` it was resolved and
  removed from Alertmanager.
- Alertmanager `amtool check-config` → `SUCCESS`; its loaded config contains the `local-null`
  receiver only.
- Grafana `/api/health` → `database: ok`, version `11.2.0`; `/api/datasources` showed the
  `Prometheus` datasource; `/api/search` showed both dashboards in the `Agentic SRE` folder.

Limitations: the Grafana admin password defaults to a local-only value (override with
`AGENTIC_SRE_GRAFANA_PASSWORD`); the scrape token is a documented local dev token; Alertmanager
delivers nothing by design. node-exporter reports the Docker Desktop Linux VM (not macOS host)
metrics and mounts `/proc` and `/sys` read-only (a `/` rootfs mount is rejected by Docker
Desktop). None of this is suitable for a shared or production deployment — this is a local
demonstration/verification stack, not a production observability backend.
