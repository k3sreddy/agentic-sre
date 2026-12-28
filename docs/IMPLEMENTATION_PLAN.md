# Implementation Plan

## Execution policy

- Phases execute sequentially; a phase is complete only when its acceptance criteria and automated
  checks have actually passed.
- Every phase ends with updated status, test results and decision records.
- Infrastructure access is limited to local Docker/kind environments. No production cluster, remote
  Git push or external account action is performed without explicit approval.
- Phase 2 does not start until Phase 1 acceptance criteria pass.

## Phase status

| Phase | Name | Status (corrected 2026-12-28 per independent completion audit) |
|---|---|---|
| 1 | Repository foundation | **Complete** |
| 2 | Backend and persistence | **Complete** |
| 3 | Observability integration | **Complete** |
| 4 | Kubernetes monitoring | **Complete** |
| 5 | AI investigation agent | **Complete** |
| 6 | Remediation planner and policy engine | **Complete** |
| 7 | Human approval and execution | **Complete** |
| 8 | Recovery validation | **Complete** |
| 9 | Dashboard | **Complete** |
| 10 | Jenkins and DevSecOps | **Implemented** — Jenkinsfile with 14 stages, statically validated by `scripts/validate_jenkinsfile.py` only (no Jenkins server exists) |
| 11 | End-to-end scenarios | **Complete** — 13/13 demo scenarios against kind (`docs/demo-results.json`, 2026-12-28) plus 3 gated kind E2E tests |
| 12 | Final engineering review | Five independent reviews completed 2026-12-28 (QA APPROVE; Python/Kubernetes/Security APPROVE WITH FINDINGS; Architect ACCEPT WITH FINDINGS; no BLOCKERs); final sign-off not recorded |

The statuses above reflect the independent completion audit evidence recorded in
[PROJECT_STATUS.md](PROJECT_STATUS.md) and [TEST_RESULTS.md](TEST_RESULTS.md). The historical
Phase 1 gate decision (2026-12-26, superseded) is recorded in
[PHASE_ACCEPTANCE.md](PHASE_ACCEPTANCE.md) and [PHASE_1_ACCEPTANCE_REPORT.md](PHASE_1_ACCEPTANCE_REPORT.md);
the execution policy line "Phase 2 does not start until Phase 1 acceptance criteria pass" is
historical — Phase 1 acceptance was resolved and Phases 2–9 were implemented.

## Phase 1 — Repository foundation (complete)

### Tasks

- [x] Inspect repository, Git state, available tools, Docker and local resources.
- [x] Initialize Git repository on `main` (no commits created).
- [x] Create the modular package layout and package markers for planned components.
- [x] Configure Poetry, Python range `>=3.12,<3.16`, dependency groups and lock file.
- [x] Configure Ruff linting/formatting, strict mypy, pytest and coverage.
- [x] Configure local pre-commit hooks and validate configuration.
- [x] Implement typed `AGENTIC_SRE_`-prefixed settings with `.env` support and safe defaults.
- [x] Implement structured JSON/console logging with request correlation context.
- [x] Implement FastAPI app factory, lifespan logging, liveness and readiness endpoints.
- [x] Implement request ID validation/echo and safe generic error responses.
- [x] Add sanitized health response schemas (`/health`, `/health/live`, `/health/ready`); disable
      `/docs` and `/openapi.json` in production and never register `/redoc`.
- [x] Add multi-stage non-root Dockerfile and hardened Compose API service.
- [x] Add README, architecture, security model, ADRs, status, plan and test result documents.
- [x] Run format, lint, type check, unit/API/security tests and pre-commit config validation.
- [x] Build image, start Compose service, verify live endpoint and Docker health status.

### Acceptance criteria

| Criterion | Evidence |
|---|---|
| Project installs successfully in project-local virtualenv | `poetry install`; `.venv` created in project |
| API starts locally | `python -m agentic_sre.api.main` + live `curl` to `127.0.0.1:8000` |
| Health endpoint returns success | `/health`, `/health/live` and `/health/ready` returned 200 with expected JSON |
| Unit tests pass | `poetry run pytest`: 18 passed |
| Linting passes | `ruff check .`, `ruff format --check .`, `mypy src` passed |
| README contains setup instructions | Commands, configuration, endpoints and limitations documented |
| Docker Compose foundation | Config validates, image builds, container becomes `healthy` |
| Security review | Local secret scan, SAST and IaC configuration scan executed on the Phase 1 tree; results and remaining gaps recorded in [TEST_RESULTS.md](TEST_RESULTS.md) and [SECURITY_MODEL.md](SECURITY_MODEL.md) |
| Independent acceptance audit | Read-only Phase 1 acceptance audit by a non-implementing reviewer, filed in [PHASE_ACCEPTANCE.md](PHASE_ACCEPTANCE.md) and [PHASE_1_ACCEPTANCE_REPORT.md](PHASE_1_ACCEPTANCE_REPORT.md), with defects dispositioned before the gate is closed |

### Phase 1 limitations

- No auth on health endpoints (static, non-sensitive payload only).
- No database, cache, Kubernetes, telemetry or LLM integration; readiness has only an application
  check.
- API versioned routes do not exist until Phase 2.
- No CI pipeline, SBOM, image scanning or Helm chart until later phases.
- No commit has been created; approval is required before committing.

## Phase 2 — Backend and persistence (next)

### Tasks

- [ ] Add PostgreSQL and Redis local Compose profile/services with secrets supplied via local env.
- [ ] Configure SQLAlchemy 2 async engine/session, Alembic migrations and separate migration owner.
- [ ] Implement the Phase 2 tables from the architecture data model: `alerts`, `incidents`,
      `alert_events`, `approvals`, `audit_events`, the agent-run and execution records
      (`investigations`, `executions`, `execution_attempts`) and `outbox_jobs`. There is no separate
      "AgentExecution" entity; see [ARCHITECTURE.md](ARCHITECTURE.md) and
      [DECISIONS.md](DECISIONS.md).
- [ ] Add append-only permissions and triggers for audit events.
- [ ] Add versioned `/api/v1` router and CRUD endpoints with Pydantic request/response schemas.
- [ ] Add consistent error envelope, pagination, authentication boundary and idempotency keys where
  needed.
- [ ] Readiness checks for PostgreSQL (and Redis only where required).
- [ ] Tests: migrations, repositories, CRUD API, validation errors, audit append-only enforcement,
  log sanitization.
- [ ] Update status, test results and decisions.

### Acceptance criteria

- PostgreSQL starts; migrations upgrade and downgrade on a clean test database.
- CRUD tests pass for all Phase 2 models.
- OpenAPI documentation lists the versioned routes.
- Sensitive fields/tokens are excluded from logs and API error responses.
- No Phase 3 alert-ingestion logic is added before persistence tests pass.

## Phase 3 — Observability integration

- [ ] Prometheus, Alertmanager and Loki clients with timeouts, bounded queries and tests.
- [ ] Alertmanager webhook ingestion with authentication, validation, dedupe and fingerprinting.
- [ ] Correlate by namespace, workload and time window; create/update incidents idempotently.
- [ ] OpenTelemetry tracing and structured request/job context propagation.
- [ ] Simulated alert fixtures and mock/real integration tests.

**Acceptance:** simulated alert reaches API; one incident is created; duplicate alerts do not create
duplicates; metrics/logs can be retrieved from local mock/real services.

## Phase 4 — Kubernetes monitoring

- [ ] Official Python Kubernetes client behind read-only interface.
- [ ] Inspect namespaces, pods, Deployments, ReplicaSets, nodes, events, pod logs, resource
  requests/limits, readiness, restarts and rollout status.
- [ ] Mock Kubernetes clients for unit tests; least-privilege investigator RBAC.
- [ ] Dedicated kind integration tests with no production kubeconfig.
- [ ] Collector limits, redaction and evidence identifiers.

**Acceptance:** read-only queries work against mocks and a disposable cluster; no write permission is
granted to the monitoring role; RBAC tests prove denied Secret access and mutations.

## Phase 5 — AI investigation agent

- [ ] Ollama integration with configurable model endpoint plus OpenAI-compatible provider.
- [ ] Versioned prompt templates and Pydantic structured output schema.
- [ ] Evidence-citation validation, explicit observation/hypothesis/missing-data separation.
- [ ] Timeouts, bounded retries, fallback and investigation history.
- [ ] Mock LLM tests and optional local Ollama integration tests.
- [ ] Prompt-injection and invalid-output fixtures.

**Acceptance:** facts come only from collected evidence; invalid outputs are rejected; missing
evidence is reported; the system works with a mock provider and without Ollama.

## Phase 6 — Remediation planner and policy engine

- [ ] Typed action catalog: restart Deployment, bounded scale, rollback, escalation notification.
- [ ] Immutable plans with incident, target, parameters, reason, evidence IDs, expected impact, risk,
  preconditions, timeout, rollback plan and approval requirement.
- [ ] Deterministic policy engine with versioned rules, dry-run mode and default deny.
- [ ] Validate namespace, resource, limits, mode, risk and approval requirements.
- [ ] Policy unit tests and API tests.

**Acceptance:** unauthorized/out-of-scope/unknown actions rejected; limits enforced; dry-run
supported; LLM recommendation cannot override policy.

## Phase 7 — Human approval and execution

- [ ] OIDC identity boundary and local-only development identity provider.
- [ ] Operator request and separate approver role; expiring, single-use, hash-bound approvals.
- [ ] Separate executor process/service account and allowlisted typed handlers.
- [ ] Idempotency, leases, action timeouts, rate limits, target UID prechecks and drift detection.
- [ ] Audit for requester, approver, execution attempt and result.
- [ ] Tests for unapproved, self-approved, replayed, stale and duplicate actions.

**Acceptance:** only approved allowed actions execute; duplicate/stale/concurrent requests are safe;
audit identifies actor and result; executor has no LLM access.

## Phase 8 — Recovery validation

- [ ] Postcondition checks for readiness, restarts, rollout, service endpoints and Prometheus.
- [ ] Validation deadlines and `resolved` / `not_resolved` / `inconclusive` outcomes.
- [ ] Escalation on failed or inconclusive validation; missing data never resolves.
- [ ] Persist validation evidence and timeline updates.

**Acceptance:** recovery only marked resolved on fresh positive evidence; failed/inconclusive cases
escalate and are recorded.

## Phase 9 — Dashboard

- [ ] React + TypeScript dashboard served same-origin with API/session protection.
- [ ] Views: infrastructure health, active incidents, alert history, investigation results,
  remediation proposals, approval queue, execution history, recovery status, audit history.
- [ ] Clearly label deterministic observations versus AI hypotheses; handle API failures gracefully.
- [ ] Browser smoke and component tests as feasible.

**Acceptance:** dashboard connects to backend; full incident lifecycle visible; approval workflow
usable by authorized roles; errors handled visibly.

## Phase 10 — Jenkins and DevSecOps

- [ ] Root Jenkinsfile and reusable shared library functions.
- [ ] Pipeline: checkout, dependency install, lint/format, type check, unit, integration, SAST,
  secret scan, dependency scan, container build/scan, SBOM, image publish, Helm validation,
  disposable test deployment, smoke tests.
- [ ] Docker image scanning and SBOM generation with retained artifacts.
- [ ] Helm chart, RBAC, NetworkPolicies, probes, resource limits and security contexts.
- [ ] Terraform kind module and optional Ansible RKE2 role with validation status recorded.

**Acceptance:** Jenkins syntax/pipeline steps validated as far as local environment allows; scans and
SBOM execute; image builds; Helm manifests validate; no failing security control is bypassed.

## Phase 11 — End-to-end scenarios

Executable simulations for:

1. CrashLoopBackOff
2. Pending pod due to resource constraints
3. Failed Deployment rollout
4. High CPU
5. High memory
6. Node NotReady
7. Persistent volume capacity alert
8. Service availability failure

Each scenario demonstrates the supported lifecycle: Alert → Investigation → Root Cause → Plan →
Approval → Execution (where a safe action exists) → Validation → Report. Scenarios without a safe
write action end in investigation and escalation.

**Acceptance:** all eight scenarios have automated tests or reproducible simulation instructions and
documented results using local environments only.

## Phase 12 — Final engineering review

- [ ] Review code quality, architecture, security, RBAC, API contracts, migrations, logging,
  observability, error handling, coverage, container security, manifests and documentation.
- [ ] Produce `FINAL_ARCHITECTURE.md`, `THREAT_MODEL.md`, `OPERATIONS_RUNBOOK.md`, `DEMO_GUIDE.md`,
  `INTERVIEW_GUIDE.md` and `KNOWN_LIMITATIONS.md`.
- [ ] Reconcile every claim against executed evidence.

**Acceptance:** final review completed, known limitations documented and no unverified production
readiness claim made.

## Cross-phase testing strategy

- **Unit:** every agent with fake adapters; policy decision tables; schema/citation validation;
  prompt-injection fixtures.
- **API/integration:** real PostgreSQL/Redis via local containers; API authorization; approval
  concurrency; mock and real observability clients.
- **Kubernetes integration:** dedicated kind cluster with read-only and executor RBAC proofs.
- **End-to-end:** fault-injected demo workloads; deterministic fake LLM in fast tests; optional
  Ollama evaluation.
- **Security/reliability:** audit append-only checks, denied RBAC, stale targets, duplicate execution,
  telemetry outages and timeouts.

## Proposed SLOs (to be baselined, not measured claims)

| Proposed SLI/SLO | Measurement |
|---|---|
| 99.9% valid authenticated Alertmanager webhooks accepted over 30 days | API counter by status class |
| Ingest-to-durable incident p95 ≤ 1 second | request receipt to committed incident/outbox time |
| Deterministic evidence bundle p95 ≤ 20 seconds | agent span / DB timestamps |
| LLM hypothesis p95 ≤ 2 minutes when model is available | agent span / DB timestamps |
| Approval-to-executor-start p95 ≤ 15 seconds | approval commit to lease timestamp |
| <0.5% of active workflows exceed step deadline without escalation | workflow deadline monitor |

Safety invariants are test gates, not SLO targets: every write has a matching plan hash, policy
decision and approval; no incident is resolved without postcondition evidence.
