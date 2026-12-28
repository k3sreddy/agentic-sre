# Agentic SRE – Autonomous Infrastructure Operations Platform

Agentic SRE is a modular platform for investigating Kubernetes incidents with AI assistance and
executing only policy-authorized, human-approved remediation actions. The current implementation
covers the full local lifecycle:

**Alert → Incident → Evidence → AI Investigation → Policy → Approval → Allowlisted Kubernetes
Execution → Independent Recovery Verification → Audit Report**

> **Current status:** Stages 1–9 are implemented and independently audited (2026-12-28):
> 259 tests passing at 92.69% coverage, 13/13 kind E2E demonstration scenarios, clean
> ruff/mypy/semgrep/gitleaks/trivy gates, and a five-role independent review with zero
> BLOCKERs. Evidence, limitations and the acceptance verdict are tracked in
> [`docs/COMPLETION_AUDIT_REPORT.md`](docs/COMPLETION_AUDIT_REPORT.md),
> [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md) and
> [`docs/TEST_RESULTS.md`](docs/TEST_RESULTS.md). No production infrastructure is used.

## Implemented capabilities

- **Persistence and migrations:** SQLAlchemy 2 models for alerts, incidents, evidence,
  investigations, policy decisions, remediation plans, approvals, executions, execution attempts,
  recovery verifications and hash-chained audit events. Versioned migrations
  (`0001_initial`, `0002_audit_append_only`) with PostgreSQL append-only audit trigger.
- **Deterministic policy:** allowlisted action catalogue (`restart_deployment`,
  `rollback_deployment`, `scale_deployment`, `update_resource_limits`), scenario risk
  classification, bounded parameter validation, immutable plan creation and SHA-256 plan hashes.
- **AI investigation with fallback:** Ollama and fake providers; structured evidence redaction,
  prompt-injection neutralisation, strict output schema/evidence-reference validation, and a
  deterministic baseline that keeps policy evaluation safe when the LLM is unavailable or invalid.
- **Human approval workflow:** plan-bound approvals with TTL/expiry, separation of duties
  (self-approval forbidden), one-time use, hash re-verification before approval and execution.
- **Controlled Kubernetes execution:** typed allowlisted actions only; exact plan-hash, approval
  status/expiry, namespace scope and idempotency-key validation immediately before mutation;
  bounded timeouts/retries; persistent attempt records; structured audit events.
- **Independent recovery verification:** fresh post-execution evidence across deployment rollout,
  pod readiness, resource health, service availability and PVC capacity; outcomes `recovered`,
  `partially_recovered`, `not_recovered`, `verification_failed` linked to incident, plan and
  execution.
- **API, auth and observability:** bearer-token auth with `viewer`/`operator`/`approver`/`admin`
  RBAC, correlation ID propagation, secret redaction, Prometheus `/metrics`, HTML `/dashboard`
  and JSON dashboard endpoints backed by persisted data, SHA-256 audit chain verification.
- **Delivery assets:** hardened multi-stage Dockerfile, Docker Compose with PostgreSQL 16, Redis 7
  and migration startup; Jenkinsfile with shared-library steps; least-privilege Kubernetes RBAC,
  PVC-backed API deployment and synthetic demo workloads.

## Prerequisites

- Python 3.12–3.15 (local development uses 3.14.11) and Poetry 2.x
- Docker with Docker Compose (verified with Docker 29.10.2 and Compose v5.3.0)
- Optional for Kubernetes demo: `kind` and `kubectl`
- `curl` for manual checks; GNU Make optional

## Local setup

```bash
cp .env.example .env
poetry check --lock
poetry env use python3.14
poetry install
make check                 # ruff check, ruff format --check, mypy, pytest with coverage
poetry run python -m agentic_sre.api.main
```

The API listens on `http://127.0.0.1:8000` by default. Health endpoints are unauthenticated:
`GET /health`, `GET /health/live`, `GET /health/ready`.

## Authentication (local development)

All `/api/v1/**` endpoints, `/metrics` and dashboard JSON endpoints require
`Authorization: Bearer <token>`. Built-in development tokens are enabled only outside production
when `AGENTIC_SRE_AUTH_TOKENS` is unset:

| Token | Role(s) | Capabilities |
|---|---|---|
| `local-dev-viewer-token` | viewer | Read workflow data, dashboard, audit, metrics |
| `local-dev-operator-token` | operator | Ingest alerts, collect evidence, investigate, evaluate policy, request approval, execute, verify recovery |
| `local-dev-approver-token` | approver | Approve/reject plans (cannot self-approve or execute) |
| `local-dev-admin-token` | admin | Operate + approve + read audit |

Production refuses built-in tokens: `AGENTIC_SRE_AUTH_TOKENS` must be a JSON object mapping
token strings to `{"username": ..., "roles": [...]}` with roles from `viewer`, `operator`,
`approver`, `admin`. Without it, production auth returns `503` while health stays up.

## API overview

| Method | Path | Role | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/alerts` | operator/admin | Ingest alert (idempotent by `uid`), create/reuse incident |
| `GET` | `/api/v1/alerts`, `/api/v1/incidents`, `/api/v1/incidents/{id}` | reader | List/read persisted alerts and incidents |
| `POST` | `/api/v1/incidents/{id}/evidence` | operator/admin | Collect fresh Kubernetes/alert evidence |
| `POST` | `/api/v1/incidents/{id}/investigate` | operator/admin | Run AI investigation with validated fallback |
| `POST` | `/api/v1/incidents/{id}/evaluate-policy` | operator/admin | Deterministic policy evaluation + immutable plan |
| `GET` | `/api/v1/incidents/{id}/{evidence,investigations,policy-decisions,plans,executions,recovery-verifications}` | reader | Persisted stage history |
| `GET` | `/api/v1/plans`, `/api/v1/plans/{id}` | reader | Read plans and hashes |
| `POST` | `/api/v1/plans/{id}/approval-requests` | operator/admin | Request approval (TTL bounded) |
| `POST` | `/api/v1/approvals/{id}/decision` | approver/admin | Approve/reject; self-approval forbidden |
| `GET` | `/api/v1/approvals`, `/api/v1/approvals/{id}` | reader | Persisted approvals |
| `POST` | `/api/v1/executions` | operator/admin | Validate approval/hash/expiry/idempotency then execute |
| `GET` | `/api/v1/executions`, `/api/v1/executions/{id}`, `/api/v1/recovery-verifications` | reader | Execution attempts and verification history |
| `POST` | `/api/v1/incidents/{id}/verify-recovery` | operator/admin | Fresh independent recovery verification |
| `GET` | `/api/v1/audit`, `/api/v1/audit/verify` | reader | Hash-chained audit trail and tamper verification |
| `GET` | `/api/v1/dashboard/overview`, `/api/v1/dashboard/incidents/{id}` | reader | Dashboard data from persisted state |
| `GET` | `/metrics` | reader | Prometheus text metrics (`agentic_sre_*`, HTTP/middleware metrics) |
| `GET` | `/dashboard` | unauthenticated shell | HTML dashboard (prompts for token in browser, stored in sessionStorage) |
| `GET` | `/health`, `/health/live`, `/health/ready` | none | Liveness/readiness (readiness includes `database`/`redis` checks when configured) |

Interactive OpenAPI docs (`/docs`, `/openapi.json`) are available outside production only; Redoc
is never registered. Every response carries `X-Request-ID`; a valid client value is echoed and
also exposed as `X-Correlation-ID`, otherwise a new ID is generated.

## Configuration

Settings use the `AGENTIC_SRE_` prefix and optional `.env` file (see `.env.example`).

| Variable | Default | Description |
|---|---|---|
| `AGENTIC_SRE_ENVIRONMENT` | `development` | `development`, `test`, `production` |
| `AGENTIC_SRE_LOG_LEVEL` | `INFO` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL` |
| `AGENTIC_SRE_LOG_JSON` | `true` | JSON or console logs |
| `AGENTIC_SRE_API_HOST` / `AGENTIC_SRE_API_PORT` | `127.0.0.1` / `8000` | API bind |
| `AGENTIC_SRE_DATABASE_URL` | `sqlite:///:memory:` | SQLAlchemy URL (Compose: PostgreSQL via psycopg) |
| `AGENTIC_SRE_AUTO_CREATE_SCHEMA` | `true` | Create schema on startup for local dev; Compose uses migrations |
| `AGENTIC_SRE_REDIS_URL` | empty | Optional Redis URL for readiness |
| `AGENTIC_SRE_AUTH_TOKENS` | empty | JSON token map for explicit identities |
| `AGENTIC_SRE_DEV_TOKENS_ENABLED` | `true` | Enables built-in dev tokens outside production |
| `AGENTIC_SRE_LLM_PROVIDER` | `ollama` | `ollama`, `fake` or `none` |
| `AGENTIC_SRE_OLLAMA_BASE_URL` / `AGENTIC_SRE_OLLAMA_MODEL` | `http://127.0.0.1:11434` / `llama3.2:1b` | Ollama endpoint/model |
| `AGENTIC_SRE_LLM_TIMEOUT_SECONDS` / `AGENTIC_SRE_LLM_MAX_RETRIES` | `20` / `1` | LLM bounds |
| `AGENTIC_SRE_ALLOWED_NAMESPACES` | `agentic-sre-demo` | Executor/verifier namespace scope (comma-separated) |
| `AGENTIC_SRE_KUBECONFIG_PATH` / `AGENTIC_SRE_KUBE_CONTEXT` | empty | Optional Kubernetes client overrides |
| `AGENTIC_SRE_EXECUTION_TIMEOUT_SECONDS` / `AGENTIC_SRE_EXECUTION_MAX_RETRIES` | `60` / `1` | Execution bounds |
| `AGENTIC_SRE_PLAN_TTL_SECONDS` / `AGENTIC_SRE_APPROVAL_TTL_SECONDS` | `86400` / `3600` | Lifecycle TTLs |
| `AGENTIC_SRE_METRICS_ENABLED` | `true` | Metrics endpoint/recording |

## Docker Compose

```bash
docker compose config --quiet
docker compose up --build -d
docker compose ps
curl -sS http://127.0.0.1:8000/health/ready
docker compose down
```

Compose runs `postgres:16-alpine` (`127.0.0.1:55432->5432`), `redis:7-alpine`
(`127.0.0.1:56379->6379`) and the API (`127.0.0.1:8000->8000`). The API container waits for
both to become healthy, runs `python -m agentic_sre.persistence.migrate upgrade`, then starts
`python -m agentic_sre.api.main` with schema auto-creation disabled, read-only root filesystem,
UID/GID `10001` and all capabilities dropped. See [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Kubernetes demo and end-to-end validation

```bash
bash scripts/run_kind_demo.sh
```

This creates/uses the isolated kind cluster `agentic-sre` (never `ai-autonomy-demo`), loads
synthetic workloads and the local API image, applies the least-privilege RBAC and PVC-backed API
deployment, checks in-cluster readiness and runs `demonstration.py` (13 scenarios: 1 real
positive recovery + 12 negative cases). Results are persisted to `docs/demo-results.json`; see
[`docs/DEMO_AND_E2E.md`](docs/DEMO_AND_E2E.md).

```bash
# Full tests including real kind E2E and PostgreSQL migration/trigger test
AGENTIC_SRE_RUN_KIND_E2E=1 \
AGENTIC_SRE_TEST_POSTGRES_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre_test" \
.venv/bin/python -m pytest -q
```

## CI

`Jenkinsfile` and `jenkins/shared-library/vars/` define Python quality checks, image build/scan
and manifest validation. `scripts/validate_jenkinsfile.py` performs static validation; no Jenkins
controller was available locally, so pipeline execution on Jenkins remains unverified. See
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Repository layout

```text
src/agentic_sre/
  api/            FastAPI app, middleware, bearer auth, workflow/observability routes, dashboard HTML
  core/           settings, structured logging, metrics, redaction, local identity/security helpers
  persistence/    SQLAlchemy models, Database manager, versioned migrations
  policy/         deterministic policy, action allowlist, plan hash
  llm/            investigation prompt/validation, Ollama/Fake providers
  execution/      allowlisted remediation executor and Kubernetes gateway
  recovery/       independent recovery verifier
  workflow/       lifecycle orchestration service used by API, demo and tests
  audit.py        SHA-256 hash-chained audit trail
tests/            unit, API, integration (migrations/manifests), policy, execution, recovery, E2E
infrastructure/   Kubernetes base manifests (namespaces, RBAC, API/PVC) and demo workloads
jenkins/          Jenkins shared-library steps
scripts/          kind demo runner and Jenkinsfile static validator
dashboard/        Dashboard HTML copy
demonstration.py  13-scenario positive/negative demonstration
docs/             architecture, security, deployment, demo/E2E, review and acceptance docs
```

## Documentation

**Start here (knowledge transfer, 2026-12-28):**

- [Live demonstration walkthrough](docs/DEMO_WALKTHROUGH.md) — step-by-step commands with actual outputs
- [Architecture deep dive](docs/ARCHITECTURE_DEEP_DIVE.md) — components, data flow, Mermaid diagrams
- [Operator runbook](docs/OPERATOR_RUNBOOK.md) — install, startup, health checks, daily operations
- [API reference](docs/API_REFERENCE.md) — every implemented endpoint with examples
- [Codebase guide](docs/CODEBASE_GUIDE.md) — modules, classes, tests, how to navigate
- [Security and governance guide](docs/SECURITY_AND_GOVERNANCE_GUIDE.md) — agent permissions, LLM trust boundaries, RBAC, audit
- [Troubleshooting](docs/TROUBLESHOOTING.md) — errors, diagnostics, root causes, fixes
- [Staff engineer demo script](docs/STAFF_ENGINEER_DEMO_SCRIPT.md) — 20–30 minute interview presentation

**Project records:**

- [Completion audit report](docs/COMPLETION_AUDIT_REPORT.md)
- [Project status](docs/PROJECT_STATUS.md)
- [Test results](docs/TEST_RESULTS.md)
- [Phase acceptance record](docs/PHASE_ACCEPTANCE.md)
- [Deployment and local operations](docs/DEPLOYMENT.md)
- [Demonstration and E2E verification](docs/DEMO_AND_E2E.md)
- [Implementation plan](docs/IMPLEMENTATION_PLAN.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Security model](docs/SECURITY_MODEL.md)
- [Decision log](docs/DECISIONS.md)
- [Agent workflow and OpenCode roles](docs/AGENT_WORKFLOW.md)
- [Architecture decision records](docs/ADR/)

## Safety boundary and known limitations

- Everything is local: no production access, credentials, customer data, remote clusters or
  external infrastructure changes. The unrelated kind cluster `ai-autonomy-demo` is never touched.
- Deterministic policy and approval validation control execution; LLM output never directly
  authorizes or performs remediation, and Kubernetes mutations are limited to allowlisted typed
  actions in `AGENTIC_SRE_ALLOWED_NAMESPACES`.
- No local Ollama daemon is available; Ollama unavailability/fallback is tested, success paths use
  the deterministic fake provider.
- No Jenkins server is installed; the pipeline was structurally validated only.
- `trivy image` reports base-image OS CVEs with no fixed versions and a setuptools finding that
  `pip show setuptools` confirms is not installed in the runtime image; see
  [`docs/TEST_RESULTS.md`](docs/TEST_RESULTS.md) for the full scan record and residual risk.
