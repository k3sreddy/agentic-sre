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
| LLM provider | `ollama` at `http://host.docker.internal:11434`, falls back to deterministic investigation output when unavailable |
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
  `infrastructure/kubernetes/demo/workloads.yaml`.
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

## 3. Jenkins pipeline

`Jenkinsfile` plus `jenkins/shared-library/vars/{runPythonQualityChecks,buildAndScanImage}.groovy`
define the CI stages (Python quality checks, image build/scan, manifest validation).
Static validation:

```bash
.venv/bin/python scripts/validate_jenkinsfile.py
# Jenkinsfile validation passed: Jenkinsfile
```

Limitations: no Jenkins controller/agent or Groovy runtime is installed locally; the
Jenkinsfile was structurally validated, not executed on Jenkins.

## 4. Cleanup

```bash
docker compose down
# Only if you explicitly want to remove the isolated demo cluster:
# kind delete cluster --name agentic-sre
```

Do not delete or modify the unrelated `ai-autonomy-demo` cluster.
