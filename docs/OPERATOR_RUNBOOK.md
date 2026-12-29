# Operator Runbook — Agentic SRE (local/disposable environment)

Operational procedures for installing, starting, verifying, restarting and recovering the
Agentic SRE stack. Everything described here runs on the local machine against local,
disposable infrastructure.

**Audience:** operators running the local demo/development stack.
**Companion documents:** [`ARCHITECTURE.md`](ARCHITECTURE.md),
[`ARCHITECTURE_DEEP_DIVE.md`](ARCHITECTURE_DEEP_DIVE.md), [`CODEBASE_GUIDE.md`](CODEBASE_GUIDE.md),
[`DEPLOYMENT.md`](DEPLOYMENT.md), [`API_REFERENCE.md`](API_REFERENCE.md),
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md), [`DEMO_WALKTHROUGH.md`](DEMO_WALKTHROUGH.md),
[`STAFF_ENGINEER_DEMO_SCRIPT.md`](STAFF_ENGINEER_DEMO_SCRIPT.md),
[`SECURITY_AND_GOVERNANCE_GUIDE.md`](SECURITY_AND_GOVERNANCE_GUIDE.md),
[`DEMO_AND_E2E.md`](DEMO_AND_E2E.md), [`DECISIONS.md`](DECISIONS.md).

## Evidence labels used in this runbook

| Label | Meaning |
|---|---|
| **OBSERVED (2026-12-28)** | Output actually captured during the live walkthrough executed on 2026-12-28. |
| **SCHEMA/CONFIG-DERIVED** | Derived directly from repository files (Makefile, `docker-compose.yml`, route code, module docstrings). Not re-run for this document. |
| **EXPECTED / ILLUSTRATIVE** | What the command should produce under normal conditions; shape shown for orientation, values may differ per environment. |

No command output in this document was invented: observed outputs come from the verified
walkthrough record; everything else is labelled as derived or expected.

---

## Safety boundaries (apply to every procedure)

1. **Never run `docker compose down -v`.** The `-v` flag deletes the `pgdata` named volume and
   destroys all persisted workflow state and the hash-chained audit trail. Use plain
   `docker compose down` (Procedure 11) or `make down`.
2. **Never touch the kind cluster `ai-autonomy-demo`.** It is an unrelated pre-existing cluster.
   Always pass `--context kind-agentic-sre` (or use `AGENTIC_SRE_DEMO_CONTEXT=kind-agentic-sre`),
   which is what `scripts/run_kind_demo.sh` does by default (**SCHEMA/CONFIG-DERIVED**).
3. **No production access.** There are no production credentials, no remote clusters and no
   external infrastructure in this repository. All bearer tokens documented here are local
   development tokens already public in the repository (`src/agentic_sre/core/security.py`).
4. **Do not read or commit `.env`.** Only `.env.example` exists in the repository; a local
   `.env` is optional and must never be committed.
5. Destructive cluster cleanup (`kind delete cluster --name agentic-sre`) is documented in
   [`DEPLOYMENT.md`](DEPLOYMENT.md) §4 as an explicit, opt-in action only.

---

## Procedure 1 — Verify prerequisites

- **Step number:** 1
- **Objective:** Confirm the toolchain required for local development and the demo exists.
- **Prerequisites:** none.
- **Exact commands (SCHEMA/CONFIG-DERIVED from README "Prerequisites"):**

```bash
python3.14 --version          # README: Python 3.12–3.15, local development uses 3.14.11
poetry --version              # README: Poetry 2.x; OBSERVED (2026-12-28): Poetry 2.5.3
docker --version && docker compose version   # README: verified with Docker 29.10.2, Compose v5.3.0
kind version                  # optional, needed only for the Kubernetes demo
kubectl version --client      # optional, needed only for the Kubernetes demo
```

- **Expected output:** version strings for each tool; `kind`/`kubectl` may be absent if you only
  run the Compose stack (they are listed as optional in README).
- **Technical explanation:** `pyproject.toml` requires Python `>=3.12,<3.16`; the Makefile
  defaults to `PYTHON ?= python3.14` and `POETRY ?= poetry`. The Compose stack additionally
  requires Docker with the Compose v2 plugin (`docker compose`, invoked as `$(COMPOSE)` in the
  Makefile).
- **Source/test reference:** `README.md` (Prerequisites), `pyproject.toml`
  (`requires-python`), `Makefile` (top variables).
- **Troubleshooting:** missing `kind`/`kubectl` only affects the Kubernetes demo — see
  [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) ("kind context / tooling missing").

## Procedure 2 — Install dependencies into the project virtualenv

- **Step number:** 2
- **Objective:** Create `.venv` (Python 3.14) and install locked dependencies.
- **Prerequisites:** Procedure 1; repository checkout.
- **Exact command (SCHEMA/CONFIG-DERIVED from `Makefile`):**

```bash
make install
```

which expands to:

```bash
poetry env use python3.14
poetry install
```

- **Expected output:** Poetry creates/uses a Python 3.14 environment (OBSERVED (2026-12-28):
  `.venv/bin/python` is 3.14) and installs the locked dependency set; no errors.
- **Technical explanation:** Poetry resolves the project plus the `dev` dependency group
  (pytest, pytest-cov, ruff, mypy, httpx2, pre-commit) declared in `pyproject.toml`. The
  repository path contains spaces/non-ASCII characters, so the project deliberately uses
  `python -m` module execution instead of generated console scripts (recorded in
  [`DECISIONS.md`](DECISIONS.md)).
- **Source/test reference:** `Makefile` (`install` target), `pyproject.toml`
  (`[dependency-groups] dev`, `[tool.poetry] packages`), `docs/DECISIONS.md`.
- **Troubleshooting:** if `poetry install` reports a stale lockfile, run `poetry check --lock`
  (documented in README "Local setup"); do not hand-edit `poetry.lock`.

## Procedure 3 — Configure the local environment (optional)

- **Step number:** 3
- **Objective:** Provide local overrides (ports, LLM provider, database URL) for running the
  API outside Compose.
- **Prerequisites:** Procedure 2.
- **Exact commands (SCHEMA/CONFIG-DERIVED from README):**

```bash
cp .env.example .env
```

- **Expected output:** `.env` created locally; it is git-ignored and must never be committed.
- **Technical explanation:** settings are read by pydantic-settings with prefix `AGENTIC_SRE_`
  from environment variables and the optional `.env` file (see the full variable table in
  README "Configuration"). Defaults: in-memory SQLite database, LLM provider `ollama`,
  API bound to `127.0.0.1:8000`, dev tokens enabled outside production.
- **Source/test reference:** `.env.example`, `src/agentic_sre/core/config.py`
  (`env_prefix="AGENTIC_SRE_"`, `env_file=".env"`).
- **Troubleshooting:** never place real secrets in `.env.example`; reads of `.env` are blocked
  by repository guardrails. See [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).

## Procedure 4 — Start the Docker Compose stack

- **Step number:** 4
- **Objective:** Run API + PostgreSQL 16 + Redis 7 with health-gated startup and automatic
  migrations.
- **Prerequisites:** Procedures 1–2; Docker daemon running.
- **Exact commands (SCHEMA/CONFIG-DERIVED from README/Makefile):**

```bash
docker compose config --quiet   # validate the compose file (README)
make up                         # == docker compose up --build -d
docker compose ps
```

- **Expected output:** three services (`postgres`, `redis`, `api`) in a healthy state.
  **OBSERVED (2026-12-28):** api/postgres/redis all healthy; published ports are loopback-only:
  API `127.0.0.1:8000`, Postgres `127.0.0.1:55432`, Redis `127.0.0.1:56379`.
- **Technical explanation:** the compose file binds every published port to `127.0.0.1`
  (no LAN exposure), runs `postgres:16-alpine` and `redis:7-alpine` with healthchecks, and
  gates the `api` service on `condition: service_healthy` for both. The API container is
  hardened (read-only root filesystem, `cap_drop: ALL`, `no-new-privileges`, UID 10001) and its
  command is `python -m agentic_sre.persistence.migrate upgrade && python -m agentic_sre.api.main`,
  so migrations run before serving traffic with `AGENTIC_SRE_AUTO_CREATE_SCHEMA=false`.
  The API container sets `AGENTIC_SRE_ALLOW_DEV_TOKENS_ON_NON_LOOPBACK=true` because it binds
  `0.0.0.0` inside the container while the host port stays on loopback (local demo only).
- **Source/test reference:** `docker-compose.yml` (services, healthchecks, command,
  securityContext), `README.md` (Docker Compose), `tests/integration/test_manifests.py`.
- **Troubleshooting:** unhealthy services → [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md)
  ("Compose service unhealthy").

## Procedure 5 — Verify PostgreSQL

- **Step number:** 5
- **Objective:** Confirm the database accepts connections on the mapped host port.
- **Prerequisites:** Procedure 4.
- **Exact command (OBSERVED (2026-12-28)):

```bash
docker compose exec -T postgres pg_isready -U agentic_sre
```

- **Observed output (OBSERVED (2026-12-28)):**

```text
/run/postgresql:5432 - accepting connections
```

- **Technical explanation:** the compose healthcheck runs
  `pg_isready -U agentic_sre -d agentic_sre` inside the container every 5s; the host port is
  `127.0.0.1:${AGENTIC_SRE_PG_PORT:-55432}`. The database user/db are `agentic_sre`
  (password defaults to the local-only value `agentic_sre_local_dev`, overridable via
  `AGENTIC_SRE_PG_PASSWORD`).
- **Source/test reference:** `docker-compose.yml` (postgres service), `.env.example`
  (compose overrides), `.venv/bin/python` test command in README uses
  `postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre_test`.
- **Troubleshooting:** connection refused on 55432 → [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md)
  ("PostgreSQL connection refused (port 55432)").

## Procedure 6 — Verify Redis

- **Step number:** 6
- **Objective:** Confirm Redis answers `PONG` (readiness check dependency).
- **Prerequisites:** Procedure 4.
- **Exact command (OBSERVED (2026-12-28): `redis-cli ping` → `PONG`; containerized form
  matches the compose healthcheck `["CMD", "redis-cli", "ping"]`):**

```bash
docker compose exec -T redis redis-cli ping
```

- **Observed output (OBSERVED (2026-12-28)):** `PONG`
- **Technical explanation:** Redis runs with persistence disabled
  (`--save "" --appendonly no`) — it is an ephemeral readiness/queue dependency only, so
  losing it never loses workflow state (state lives in PostgreSQL). The API's
  `/health/ready` probes Redis with a 1s timeout.
- **Source/test reference:** `docker-compose.yml` (redis service), `src/agentic_sre/api/routes/health.py`
  (`_redis_ready`).
- **Troubleshooting:** no `PONG` → service not running; see "Compose service unhealthy" in
  [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).

## Procedure 7 — Check migration status (and apply if pending)

- **Step number:** 7
- **Objective:** Confirm all versioned migrations are applied; apply any that are pending.
- **Prerequisites:** Procedure 4 (Compose) — or Procedure 8 for local runs.
- **Exact commands (OBSERVED (2026-12-28) for the status check):**

```bash
docker compose exec -T api python -m agentic_sre.persistence.migrate status
```

To apply pending migrations (SCHEMA/CONFIG-DERIVED from the module docstring and the compose
startup command):

```bash
docker compose exec -T api python -m agentic_sre.persistence.migrate upgrade
```

- **Observed output (OBSERVED (2026-12-28)):**

```text
applied: ['0001_initial', '0002_audit_append_only']
pending: []
```

- **Expected output of `upgrade` when already current (SCHEMA/CONFIG-DERIVED from
  `migrate.main`):** `applied: none (up to date)`.
- **Technical explanation:** migrations are recorded in an `applied` table inside the target
  database; `0001_initial` creates the schema via SQLAlchemy metadata (dialect-neutral DDL)
  and `0002_audit_append_only` installs the PostgreSQL append-only audit trigger (downgrade
  supported). The API container runs `upgrade` automatically at startup, so a fresh Compose
  boot never serves requests against an unmigrated database.
- **Source/test reference:** `src/agentic_sre/persistence/migrate.py`
  (`MIGRATION_VERSIONS`, `status()`, `main()`), `tests/integration/test_migrations.py`,
  `docker-compose.yml` (`command`).
- **Troubleshooting:** migration failures, non-empty `pending` →
  [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) ("Migration failures").

## Procedure 8 — Run the API locally without Docker (alternative)

- **Step number:** 8
- **Objective:** Start the FastAPI service directly on the host for development.
- **Prerequisites:** Procedure 2; optionally Procedure 3 (defaults use in-memory SQLite).
- **Exact commands (SCHEMA/CONFIG-DERIVED from Makefile/README):**

```bash
make run                            # == poetry run python -m agentic_sre.api.main
# or, using the project virtualenv directly:
.venv/bin/python -m agentic_sre.api.main
```

- **Expected output (EXPECTED/ILLUSTRATIVE):** uvicorn binds `AGENTIC_SRE_API_HOST:AGENTIC_SRE_API_PORT`
  (defaults `127.0.0.1:8000`) with access log disabled and structlog JSON application logs;
  `application.startup` is logged with service, environment and version.
- **Technical explanation:** `agentic_sre.api.main` builds the app via `create_app(settings)`,
  which wires persistence, the lazy Kubernetes gateway, the LLM provider, the remediation
  service, identities, middleware and exception handlers. With the default
  `AGENTIC_SRE_DATABASE_URL=sqlite:///:memory:` the schema is auto-created
  (`auto_create_schema=true` default) and Redis checks are skipped (empty `redis_url`).
- **Source/test reference:** `Makefile` (`run`), `src/agentic_sre/api/main.py`,
  `src/agentic_sre/api/app.py` (`create_app`, `lifespan`), `.env.example`.
- **Troubleshooting:** port already in use or auth misconfiguration →
  [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) ("401 / auth not configured", "API will not start").

## Procedure 9 — Health checks

- **Step number:** 9
- **Objective:** Verify liveness and readiness of the running API (Compose or local run).
- **Prerequisites:** Procedure 4 or 8.
- **Exact commands (OBSERVED (2026-12-28)):

```bash
curl -sS http://127.0.0.1:8000/health/live
curl -sS http://127.0.0.1:8000/health/ready
```

- **Observed output (OBSERVED (2026-12-28)):**

```text
# /health/live
{"status":"ok","service":"agentic-sre-api","version":"1.0.0"}

# /health/ready
{"status":"ok","service":"agentic-sre-api","version":"1.0.0","checks":{"application":"ok","database":"ok","redis":"ok"}}
```

- **Technical explanation:** health endpoints are unauthenticated and return no dependency or
  secret information beyond sanitized check names. `/health/ready` reports `database: ok`
  when the configured (non-in-memory-SQLite) database pings, `redis: ok` when `PING` succeeds,
  and returns **HTTP 503 with `status: "degraded"`** if any check fails. The compose healthcheck
  itself polls `/health/live` from inside the container. `GET /health` (router root) is an
  alias of liveness. There is also an authenticated `GET /metrics` (Prometheus text) — see
  [`API_REFERENCE.md`](API_REFERENCE.md).
- **Source/test reference:** `src/agentic_sre/api/routes/health.py`, `src/agentic_sre/api/schemas/health.py`,
  `tests/api/test_health.py`, `docker-compose.yml` (api healthcheck).
- **Troubleshooting:** `degraded` or 503 → check `checks` map to find the failing dependency;
  see [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).

## Procedure 10 — kind cluster connectivity and workloads

- **Step number:** 10
- **Objective:** Confirm the isolated demo cluster, correct context, namespaces and workloads
  are present before running the demo.
- **Prerequisites:** `kind` and `kubectl` installed (Procedure 1); Procedures 4–7 for the API
  image used by the demo.
- **Exact commands (SCHEMA/CONFIG-DERIVED from `scripts/run_kind_demo.sh`; observed state
  noted below):**

```bash
kind get clusters
kubectl config current-context
kubectl --context kind-agentic-sre get namespaces
kubectl --context kind-agentic-sre -n agentic-sre-demo get deploy,pods
kubectl --context kind-agentic-sre -n agentic-sre-system get deploy,pvc
```

- **Observed state (OBSERVED (2026-12-28)):**
  - `kind get clusters` includes `agentic-sre` (in use) and `ai-autonomy-demo` (**never touch**).
  - Current context: `kind-agentic-sre`.
  - Namespaces: `agentic-sre-demo` (workloads `web`, `crash-demo`) and `agentic-sre-system`
    (Deployment `agentic-sre-api`, PVC `agentic-sre-data`).
- **Technical explanation:** `scripts/run_kind_demo.sh` creates the cluster if absent
  (`kind create cluster --name agentic-sre --wait 90s`), loads required images
  (`nginxinc/nginx-unprivileged:1.27-alpine`, `busybox:1.36`, `agentic-sre-api:local`),
  applies `infrastructure/kubernetes/base/{namespace,rbac}.yaml` and
  `infrastructure/kubernetes/demo/workloads.yaml` with an explicit `--context`, waits for the
  `web` rollout, then applies `base/api.yaml`, restarts and waits for the API deployment and
  checks in-cluster readiness by exec-ing `python -c ... urlopen('http://127.0.0.1:8000/health/ready')`.
  It runs every kubectl invocation with `--context "${AGENTIC_SRE_DEMO_CONTEXT:-kind-agentic-sre}"`
  so it can never address the other cluster.
- **Source/test reference:** `scripts/run_kind_demo.sh`, `infrastructure/kubernetes/**`,
  `tests/e2e/test_kind_e2e.py` (gated by `AGENTIC_SRE_RUN_KIND_E2E=1`).
- **Troubleshooting:** wrong context, missing workloads, CrashLoopBackOff on `crash-demo`
  (intentional) → [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).

## Procedure 11 — Daily operations

- **Step number:** 11
- **Objective:** Routine health, log, demo and quality checks.
- **Prerequisites:** Procedures 4–7 (and 10 for demo/tests).
- **Exact commands:**

```bash
# Stack status and API logs (SCHEMA/CONFIG-DERIVED from Makefile/README)
docker compose ps
make logs                                  # == docker compose logs -f api

# Health (OBSERVED 2026-12-28, see Procedure 9)
curl -sS http://127.0.0.1:8000/health/live
curl -sS http://127.0.0.1:8000/health/ready

# Authenticated reads need a bearer token (local dev tokens; see API_REFERENCE.md)
curl -sS -H 'Authorization: Bearer local-dev-viewer-token' http://127.0.0.1:8000/api/v1/incidents
curl -sS -H 'Authorization: Bearer local-dev-viewer-token' http://127.0.0.1:8000/metrics

# Full kind demo: 13 scenarios persisted to docs/demo-results.json (OBSERVED 2026-12-28: 13/13)
bash scripts/run_kind_demo.sh

# Quality gates (SCHEMA/CONFIG-DERIVED from Makefile/pyproject)
make lint        # ruff check . && ruff format --check .
make typecheck   # mypy src
make test        # pytest (coverage gate --cov-fail-under=90)
make check       # lint + typecheck + test

# Full suite including kind E2E and PostgreSQL migration/trigger tests (OBSERVED 2026-12-29:
# 268 passed, coverage 92.65%; one earlier run hit a transient crash-demo E2E timing failure
# and passed on isolated rerun and full rerun)
AGENTIC_SRE_RUN_KIND_E2E=1 \
AGENTIC_SRE_TEST_POSTGRES_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre_test" \
.venv/bin/python -m pytest -q

# Static Jenkinsfile validation (still part of the gates)
.venv/bin/python scripts/validate_jenkinsfile.py Jenkinsfile

# Local platform tooling checks (new 2026-12-29; see Procedure 15)
make helm-lint          # helm lint --strict infrastructure/helm/agentic-sre
make terraform-check    # terraform fmt -check -recursive + validate (in infrastructure/terraform)
make ansible-check      # ansible-playbook syntax check
```

- **Expected output:** `make check` exits 0; the full suite prints `268 passed` with coverage
  above 90% (OBSERVED 2026-12-29: `268 passed`, `92.65%`–`92.71%` across runs); `run_kind_demo.sh` reports 13/13
  scenarios and writes `docs/demo-results.json` (OBSERVED (2026-12-28)); Jenkinsfile validation
  prints `Jenkinsfile validation passed: Jenkinsfile` (SCHEMA/CONFIG-DERIVED from
  `docs/DEPLOYMENT.md` §3).
- **Technical explanation:** tests default to coverage gate 90% (`--cov-fail-under=90` in
  `pyproject.toml`); the E2E tests self-skip unless `AGENTIC_SRE_RUN_KIND_E2E=1`. The kind
  demo and investigation fallback behave deterministically when Ollama is absent (see
  [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md), "Ollama connection refused").
- **Source/test reference:** `Makefile`, `pyproject.toml` (`[tool.pytest.ini_options]`),
  `tests/e2e/test_kind_e2e.py`, `scripts/validate_jenkinsfile.py`, `demonstration.py`.
- **Troubleshooting:** failures in any check → [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).

## Procedure 12 — Shutdown

- **Step number:** 12
- **Objective:** Stop the Compose stack cleanly without data loss.
- **Prerequisites:** none.
- **Exact command (SCHEMA/CONFIG-DERIVED from Makefile/README):**

```bash
docker compose down        # == make down; NEVER add -v
```

- **Expected output (EXPECTED/ILLUSTRATIVE):** containers stop and the network is removed;
  the `pgdata` volume is preserved, so all data and audit history survive the next start.
- **Technical explanation:** `make down` maps to `$(COMPOSE) down` without `-v`, which is the
  safe default. Stopping only the API container (`docker compose stop api`) is also safe —
  Postgres/Redis keep running and healthchecks still pass.
- **Source/test reference:** `Makefile` (`down` target), `docker-compose.yml` (named volume
  `pgdata`).
- **Troubleshooting:** to stop only one service use `docker compose stop <service>`;
  to restart from a stopped stack run Procedure 4 again. **Never** run
  `docker compose down -v` — it destroys persisted state and the audit chain.

## Procedure 13 — Restart

- **Step number:** 13
- **Objective:** Bring a stopped or partially stopped stack back up, or roll a component.
- **Prerequisites:** Procedure 12 state (or a failed service).
- **Exact commands (SCHEMA/CONFIG-DERIVED):**

```bash
docker compose up -d            # idempotent start/recreate; == make up (with --build)
make logs                       # confirm startup: migrate upgrade then application.startup
```

For the in-cluster API deployment (SCHEMA/CONFIG-DERIVED from `scripts/run_kind_demo.sh`,
which does exactly this so a freshly loaded image/ConfigMap edit is picked up):

```bash
kubectl --context kind-agentic-sre -n agentic-sre-system rollout restart deployment/agentic-sre-api
kubectl --context kind-agentic-sre -n agentic-sre-system rollout status deployment/agentic-sre-api --timeout=180s
```

- **Expected output (EXPECTED/ILLUSTRATIVE):** `docker compose ps` shows all three services
  healthy again; the rollout status prints `deployment "agentic-sre-api" successfully rolled out`.
- **Technical explanation:** `up -d` re-applies compose config, runs pending migrations via the
  API container command, and waits on healthchecks before reporting ready. The kind rollout
  restart is intentionally part of the demo flow because `kind load docker-image` and ConfigMap
  edits are not picked up by a running pod otherwise.
- **Source/test reference:** `scripts/run_kind_demo.sh` (lines 44–47), `docker-compose.yml`
  (`command`, `depends_on`), `Makefile` (`up`).
- **Troubleshooting:** see [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) for unhealthy restarts.

## Procedure 14 — Recovery procedures

- **Step number:** 14
- **Objective:** Restore service after common failure conditions without data loss.
- **Prerequisites:** Procedures 4–7.

### 14a. API unhealthy / crashing (Compose)

1. Diagnostic: `docker compose ps` and `docker compose logs --tail=100 api` (SCHEMA/CONFIG-DERIVED).
2. Restart the API service: `docker compose up -d` (recreates only what is stale) — never
   `docker compose down -v`.
3. Verify: Procedure 9 health checks return `ok` with all checks `ok`.
4. If migrations are pending after restart, run Procedure 7 `upgrade`.

### 14b. PostgreSQL refuses connections (host port 55432)

1. Diagnostic: `docker compose ps` (postgres healthy?) and Procedure 5 `pg_isready`.
2. Fix: `docker compose up -d` to satisfy `depends_on: service_healthy`; if the host port
   collides with another local Postgres, set `AGENTIC_SRE_PG_PORT` in local `.env`
   (documented in `.env.example`) and restart — never delete the `pgdata` volume.
3. Verify: Procedure 5 output `accepting connections`, then `/health/ready` shows
   `database: ok`.

### 14c. Migrations pending or failing

1. Diagnostic: Procedure 7 `migrate status`.
2. Fix: `docker compose exec -T api python -m agentic_sre.persistence.migrate upgrade`.
3. Verify: `pending: []` (OBSERVED baseline: `applied: ['0001_initial', '0002_audit_append_only']`).

### 14d. kind cluster or API pod problems

1. Diagnostic (always with the explicit context):
   `kubectl --context kind-agentic-sre -n agentic-sre-system get pods`,
   `kubectl --context kind-agentic-sre -n agentic-sre-demo get pods`.
2. Fix: re-run `bash scripts/run_kind_demo.sh` (idempotent: creates cluster if missing,
   reapplies manifests, restarts the API deployment, re-checks in-cluster readiness).
3. Verify: Procedure 10 observed state, plus the in-cluster readiness exec from the script.
4. **Never** target `ai-autonomy-demo`; **never** delete either cluster as part of recovery.

### 14e. Audit chain reports invalid

1. Diagnostic: `curl -sS -H 'Authorization: Bearer local-dev-viewer-token' http://127.0.0.1:8000/api/v1/audit/verify`
   → `{"valid": false, ...}` would indicate tampering or an incomplete migration.
2. Fix: confirm Procedure 7 shows `0002_audit_append_only` applied (the append-only trigger is
   a PostgreSQL feature; see the known SQLite-in-kind limitation L-4 in
   [`DECISIONS.md`](DECISIONS.md) and [`SECURITY_MODEL.md`](SECURITY_MODEL.md)).
3. Verify: `valid: true` (OBSERVED baseline in the live walkthrough: audit verified).

### 14f. Full environment rebuild (last resort, still data-preserving)

1. `docker compose down` (no `-v`) → `docker compose up --build -d` → Procedure 7 status →
   Procedure 9 health → optionally Procedure 11 demo/tests.
2. Only if state must be discarded *and* the operator explicitly accepts losing all workflow
   data and audit history: the operator — not an agent — may remove the `pgdata` volume
   manually. This is outside the safety boundary of routine operations and requires explicit
   human sign-off.

## Procedure 15 — Local platform tooling (Helm, Terraform, Ansible, Ollama, Jenkins, Prometheus/Grafana)

- **Step number:** 15
- **Objective:** Operate and verify the local-only platform components added on 2026-12-29.
- **Prerequisites:** Procedures 4–7 for Compose, Procedure 10 for kind. All components are
  local-only (`kind-agentic-sre`, loopback ports, local state); never point them at other
  clusters, cloud providers or production.
- **Exact commands (OBSERVED 2026-12-29):**

```bash
# Helm chart (14 rendered resources; lint 0 failures)
helm lint --strict infrastructure/helm/agentic-sre
helm template agentic-sre infrastructure/helm/agentic-sre >/dev/null
make helm-lint

# Terraform: local kind namespaces only; state git-ignored; never run destroy
cd infrastructure/terraform
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan                 # observed: No changes (namespaces imported/applied earlier)
cd ../..

# Ansible readiness (read-only, loopback inventory)
cd automation/ansible
ansible-playbook -i inventory/hosts.ini site.yml --syntax-check
ansible-playbook -i inventory/hosts.ini site.yml   # observed: ok=14 changed=0 failed=0
cd ../..

# Ollama optional profile (host 127.0.0.1:11434; Compose API reaches http://ollama:11434)
docker compose --profile ollama up -d ollama
docker compose exec ollama ollama pull llama3.2:1b
curl -sS http://127.0.0.1:11434/api/tags
# Live investigation observed 2026-12-29: success=true, provider=ollama, model=llama3.2:1b,
# confidence 0.9, valid citations, 87.36 s via host API (8001) and 49.30 s via Compose API (8000)
docker compose logs --tail 30 ollama

# Local Jenkins sandbox (loopback 127.0.0.1:8088; executes the real Jenkinsfile)
docker compose --profile jenkins up --build -d jenkins
# or: make jenkins-up
# JCasC creates job agentic-sre-pipeline from /source; authenticate as admin
# with JENKINS_ADMIN_PASSWORD (local Compose default is local-only)
# Observed build 5: SUCCESS; lint/format, mypy, 245 unit/API tests, 16+2 skipped integration,
# semgrep 0 findings, gitleaks no leaks, pip-audit clean, image build, trivy image clean,
# kubeconform 14/14 valid, Jenkinsfile validation passed; optional kind stage skipped by design.

# Local monitoring stack (Prometheus 9090 + Grafana 3000 + Alertmanager 9093 + exporters)
docker compose --profile monitoring up -d      # or: make monitoring-up
curl -sS http://127.0.0.1:9090/-/healthy
curl -sS 'http://127.0.0.1:9090/api/v1/query?query=up'
curl -sS http://127.0.0.1:9093/api/v2/alerts
curl -sS http://127.0.0.1:3000/api/health
# Observed: all 5 targets up (api, alertmanager, node/postgres/redis exporters),
# 6 rules loaded; stopping the API fired AgenticSREApiTargetDown (pending -> firing)
# which appeared in Alertmanager and resolved after the API restarted.
```

- **Expected output:** `helm lint --strict` `1 chart(s) linted, 0 chart(s) failed`; Terraform
  `Success! The configuration is valid.` and `No changes.`; Ansible `ok=14 changed=0 failed=0`;
  Ollama `/api/tags` lists `llama3.2:1b`; Jenkins build result `SUCCESS`; Prometheus `up=1` on
  all 5 jobs with 6 rules loaded, Alertmanager `/api/v2/alerts` reachable (empty when healthy),
  Grafana `/api/health` `database: ok`.
- **Technical explanation:** the Ollama profile is CPU-only with a 2-CPU quota, `num_thread=2`,
  300 s timeout and 0 retries (defaults are untouched for other providers). The Jenkins sandbox
  runs on the host Docker socket with local shared-library snapshot and `ALLOW_LOCAL_CHECKOUT`
  because the job checks out `file:///source`; uncommitted working-tree changes are only visible
  if mounted as a temporary Git snapshot (as done for the 2026-12-29 verification). The
  monitoring profile scrapes the existing `/metrics` endpoint (read-role protected) with the
  local dev bearer token plus local Alertmanager/exporter jobs; Alertmanager's default
  `local-null` receiver holds no integrations, so nothing is notified off-machine, and all
  TSDB/alert/dashboard state stays in local named volumes. There are no external scrape
  targets and no remote write/read.
- **Source/test reference:** `infrastructure/helm/agentic-sre/`, `infrastructure/terraform/`,
  `automation/ansible/`, `infrastructure/monitoring/` (Prometheus config, alert rules,
  Alertmanager config, Grafana provisioning and dashboards), `docker-compose.yml` (`ollama`,
  `jenkins`, `monitoring` profiles), `jenkins/Dockerfile`, `jenkins/casc.yaml`,
  `tests/integration/test_manifests.py`, `tests/unit/test_llm.py`, `Makefile` (`helm-lint`,
  `terraform-check`, `ansible-check`, `ollama-up`, `jenkins-up`, `monitoring-up`).
- **Troubleshooting:** slow/timeout CPU Ollama, Helm namespace ownership, Jenkins local checkout
  or import errors, Prometheus target `down` → [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md)
  §§19–22.

---

## Related limitations (do not treat as incidents)

These are recorded, accepted limitations — see [`DECISIONS.md`](DECISIONS.md) and
[`SECURITY_MODEL.md`](SECURITY_MODEL.md):

- **L-1** no rate limiting; **L-4** SQLite-in-kind audit limits; **L-8** CI scope gaps —
  none implemented as of 2026-12-28.
- No host Ollama daemon: investigations fall back deterministically when the optional `ollama`
  Compose profile is not running (`error_type: provider_unavailable`, hypothesis = deterministic
  baseline). This is expected behavior, not a failure — see
  [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) §10. When the profile runs, CPU-only inference is
  slow (tens of seconds per investigation).
- The Jenkins controller is a loopback-only local Compose sandbox, not a shared/production CI
  service; it uses the host Docker socket and a default local admin password. Static
  Jenkinsfile validation remains part of the gates.
- Host `kubeconform`, `pip-audit` and `syft` are not installed; `kubeconform` and `pip-audit`
  run inside the local Jenkins container, `syft` is not installed there either.
