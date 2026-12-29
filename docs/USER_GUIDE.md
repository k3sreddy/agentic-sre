# Agentic SRE V1 — Complete User Guide

**Last verified:** 2026-12-29 against a live local stack (every URL below was probed; every
credential comes from `docker-compose.yml` / `src/agentic_sre/core/` defaults).

> **Scope:** local development only. Every service binds to `127.0.0.1`. No cloud, no remote
> clusters, no production. All credentials are **local dev defaults** — override them in
> `.env` before any shared use (`.env.example` lists every variable).

---

## 1. Prerequisites

| Tool | Used for | Check |
|---|---|---|
| Docker + Compose | API/Postgres/Redis/Ollama/monitoring/Jenkins | `docker version` |
| Python 3.14 + project `.venv` | running the API/tests locally | `make install` |
| kind + kubectl | isolated demo cluster | `kind get clusters` |
| (optional) Chrome, ffmpeg | rebuilding public demo assets | see `artifacts/public-demo/v1/recording-notes.md` |

```bash
make install     # create .venv and install locked dependencies
make check       # lint + typecheck + tests (quality gates)
```

## 2. How to run

### 2.1 Core stack (API + PostgreSQL + Redis)

```bash
make up                 # == docker compose up -d (builds agentic-sre-api:local)
make logs               # follow logs
curl -sS http://127.0.0.1:8000/health/ready   # {"status":"ok",...,"database":"ok","redis":"ok"}
```

### 2.2 Optional profiles

```bash
make ollama-up        # local LLM server (llama3.2:1b) on 127.0.0.1:11434
make monitoring-up    # Prometheus 9090 + Grafana 3000 + Alertmanager 9093 + exporters
make jenkins-up       # local Jenkins sandbox on 127.0.0.1:8088
```

### 2.3 Run the API on the host (walkthrough setup)

```bash
AGENTIC_SRE_API_PORT=8001 \
AGENTIC_SRE_DATABASE_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre" \
AGENTIC_SRE_REDIS_URL="redis://127.0.0.1:56379/0" \
AGENTIC_SRE_AUTO_CREATE_SCHEMA=false \
AGENTIC_SRE_KUBE_CONTEXT=kind-agentic-sre \
.venv/bin/python -m agentic_sre.api.main
```

### 2.4 End-to-end demonstration (real kind cluster)

```bash
bash scripts/run_kind_demo.sh   # prepares kind cluster agentic-sre, deploys workloads,
                                # runs demonstration.py → docs/demo-results.json (13 scenarios)
```

### 2.5 Teardown (never deletes data)

```bash
docker compose --profile monitoring --profile ollama --profile jenkins down   # NO -v: volumes kept
# kind cluster: leave running, or `kind delete cluster --name agentic-sre` (only this one)
```

**Never touch** the unrelated `ai-autonomy-demo` cluster.

---

## 3. Main URLs

### 3.1 Agentic SRE API (running now: `make up`)

| URL | What it is |
|---|---|
| **http://127.0.0.1:8000/dashboard** | **Web dashboard** (paste a dev token, press Connect) |
| http://127.0.0.1:8000/docs | Swagger UI (interactive API explorer) |
| http://127.0.0.1:8000/redoc | ReDoc reference |
| http://127.0.0.1:8000/openapi.json | OpenAPI schema |
| http://127.0.0.1:8000/health | Health summary (alias) |
| http://127.0.0.1:8000/health/live | Liveness |
| http://127.0.0.1:8000/health/ready | Readiness (app + database + redis) |
| http://127.0.0.1:8000/api/v1/… | Workflow endpoints (see §5) |
| http://127.0.0.1:8000/api/v1/metrics | Prometheus metrics (text) |

The host-run walkthrough API serves the identical set on **http://127.0.0.1:8001**.

### 3.2 Optional services

| Service | URL | Started by |
|---|---|---|
| Grafana | http://127.0.0.1:3000 (login §4) | `make monitoring-up` |
| Prometheus | http://127.0.0.1:9090 (targets: http://127.0.0.1:9090/targets) | `make monitoring-up` |
| Alertmanager | http://127.0.0.1:9093 | `make monitoring-up` |
| node-exporter | http://127.0.0.1:9100/metrics | `make monitoring-up` |
| Jenkins | http://127.0.0.1:8088 (login §4) | `make jenkins-up` |
| Ollama API | http://127.0.0.1:11434/api/tags (no UI) | `make ollama-up` |

### 3.3 Datastores and cluster (host ports)

| Component | Address | Notes |
|---|---|---|
| PostgreSQL | 127.0.0.1:**55432** (in-compose: `postgres:5432`) | db `agentic_sre` |
| Redis | 127.0.0.1:**56379** (in-compose: `redis:6379`) | db 0, no password |
| kind cluster `agentic-sre` | context `kind-agentic-sre` | demo workloads in ns `agentic-sre-demo` |

```bash
kubectl --context kind-agentic-sre get pods -n agentic-sre-demo
```

---

## 4. Default usernames and passwords

### 4.1 API bearer tokens (loopback only)

Send as `Authorization: Bearer <token>` on every `/api/v1/...` call.

| Token | Identity | Role | Typical use |
|---|---|---|---|
| `local-dev-viewer-token` | `local-viewer` | viewer | read-only: list incidents, audit, dashboard data |
| `local-dev-operator-token` | `local-operator` | operator | ingest alerts, collect evidence, investigate, evaluate policy, request approval, execute |
| `local-dev-approver-token` | `local-approver` | approver | approve/reject remediation plans (four-eyes) |
| `local-dev-admin-token` | `local-admin` | admin | everything, including approving |

Rules: dev tokens are accepted **only from 127.0.0.1**
(`AGENTIC_SRE_DEV_TOKENS_ENABLED=true`, `AGENTIC_SRE_ALLOW_DEV_TOKENS_ON_NON_LOOPBACK=false`).
The **same identity cannot request and approve** the same plan — the approver must be a
different token (four-eyes).

```bash
curl -sS -H "Authorization: Bearer local-dev-operator-token" \
     http://127.0.0.1:8000/api/v1/incidents
```

### 4.2 Service UIs

| Service | Username | Password | Override (.env) |
|---|---|---|---|
| Grafana | `admin` | `local-grafana-admin-password` | `AGENTIC_SRE_GRAFANA_USER` / `AGENTIC_SRE_GRAFANA_PASSWORD` |
| Jenkins | `admin` | `local-jenkins-admin-password` | `JENKINS_ADMIN_PASSWORD` |

### 4.3 Datastores

| Service | User | Password | Database |
|---|---|---|---|
| PostgreSQL (host port 55432) | `agentic_sre` | `agentic_sre_local_dev` | `agentic_sre` |
| Redis (host port 56379) | — | none | `0` |
| Ollama | — | none | — |

Override Postgres with `AGENTIC_SRE_PG_PASSWORD`. **These are development defaults —
never reuse them outside this machine.**

---

## 5. API endpoints at a glance

Base: `http://127.0.0.1:8000/api/v1` — full details in [`API_REFERENCE.md`](API_REFERENCE.md).

| Stage | Endpoint | Min role |
|---|---|---|
| Ingest alert → incident | `POST /alerts` | operator |
| List/get | `GET /alerts`, `GET /incidents`, `GET /incidents/{id}` | viewer |
| Evidence | `POST /incidents/{id}/evidence` · `GET …/evidence` | operator · viewer |
| AI investigation | `POST /incidents/{id}/investigate` · `GET …/investigations` | operator · viewer |
| Deterministic policy | `POST /incidents/{id}/evaluate-policy` · `GET …/policy-decisions` | operator · viewer |
| Approval request | `POST /plans/{plan_id}/approval-requests` | operator |
| Approval decision | `POST /approvals/{approval_id}/decision` | **approver/admin** |
| Execute (allowlisted) | `POST /executions` | operator |
| Verify recovery | `POST /incidents/{id}/verify-recovery` | operator |
| Audit | `GET /audit` · `GET /audit/verify` | viewer |
| Dashboard data | `GET /dashboard/overview` · `GET /dashboard/incidents/{id}` | viewer |
| Metrics | `GET /metrics` | viewer |

Minimal happy path:

```bash
T="Authorization: Bearer local-dev-operator-token"
curl -sS -X POST http://127.0.0.1:8000/api/v1/alerts -H "$T" -H "Content-Type: application/json" \
  -d '{"uid":"my-alert-001","summary":"Pod CrashLoopBackOff on deployment web","severity":"warning",
       "labels":{"scenario":"crashloopbackoff","namespace":"agentic-sre-demo","target":"web"}}'
# then: /evidence → /investigate → /evaluate-policy → approval-requests
#       → decision (local-dev-approver-token) → /executions → /verify-recovery → /audit/verify
```

---

## 6. Monitoring and alerting

```bash
make monitoring-up
```

- **Prometheus** scrapes 5 jobs (API with bearer token, Alertmanager, node/postgres/redis exporters);
  6 alert rules in `infrastructure/monitoring/rules.yml`.
- **Alertmanager** shows alerts at http://127.0.0.1:9093 but the default receiver is
  `local-null` with **no integrations** — nothing leaves this machine.
- **Grafana** ships two provisioned dashboards (*Agentic SRE — Overview* and *Infrastructure & alerts*).

Exercise an alert: `docker compose stop api` → `AgenticSREApiTargetDown` fires →
`docker compose start api` → resolves.

## 7. Quality gates and tests

```bash
make check     # ruff + mypy + pytest with coverage
make lint && make typecheck && make test
bash scripts/run_kind_demo.sh   # 13/13 E2E against real kind
```

## 8. Where to go next

| Task | Document |
|---|---|
| Every endpoint, roles, error format | `docs/API_REFERENCE.md` |
| Step-by-step live walkthrough (Stages A–I) | `docs/DEMO_WALKTHROUGH.md` |
| Deployment and profiles | `docs/DEPLOYMENT.md` |
| Day-2 operations, restarts, backups | `docs/OPERATOR_RUNBOOK.md` |
| Things going wrong | `docs/TROUBLESHOOTING.md` |
| Security model, RBAC, four-eyes | `docs/SECURITY_AND_GOVERNANCE_GUIDE.md` |
| Public demo video/screenshots | `artifacts/public-demo/v1/` |
