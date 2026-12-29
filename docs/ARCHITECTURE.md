# Architecture

## Status and scope

**Implemented and audited (2026-12-28):** project foundation plus Stages 1–9 are implemented and
verified in this repository. The completion audit recorded 13/13 demo scenarios passing against
kind (`docs/demo-results.json`), 246/246 tests at 92.63% coverage, clean ruff/mypy and zero
findings from semgrep, gitleaks and trivy. Implemented functionality includes investigation,
Kubernetes integration, LLM adapters, persistence, approvals, execution, recovery verification,
reporting/dashboard, RBAC and the Jenkins pipeline (statically validated only).

**NOT IMPLEMENTED (future target state — not present in the codebase today):**

- Transactional outbox and leased job dispatch (ADR-0003's `FOR UPDATE SKIP LOCKED` queue).
- Separate API/worker/executor processes with distinct credentials — today one process and one
  Kubernetes service account hold both the API and executor roles (see ADR-0001 status note).
- Policy re-evaluation at execution time (executor revalidates approval/plan/target state, but not
  a fresh policy decision).
- Dry-run of remediation plans (`dry_run` does not appear anywhere in `src/`).
- Rate limiting (`rate_limit` does not appear anywhere in `src/`); API rate limiting is a
  pre-production requirement (L-1).
- NetworkPolicy, TLS termination and OIDC (development token auth is used instead).

Planned sections below exist to constrain later phases and make trade-offs reviewable; where they
conflict with the current code, the code and this status note take precedence.

## Design principles

1. **Deterministic control plane, AI-assisted analysis.** Agents collect facts and produce
   schema-validated outputs. Policy, state transitions, authorization and execution are deterministic
   code, never LLM decisions.
2. **Least privilege by process.** The API has no Kubernetes credentials; the read-only worker has
   no write permissions; only the executor can mutate allowlisted resources, and it has no LLM access.
   *(Target state: not yet achieved — today a single process and a single Kubernetes service account
   hold both API and executor roles; process/service-account separation is future work.)*
3. **Durable state before side effects.** PostgreSQL is the source of truth. Work is dispatched
   through an outbox and leases so retries cannot silently lose or duplicate actions.
   *(PostgreSQL as source of truth is implemented; outbox/lease dispatch is not — see status note.)*
4. **Explicit approval and audit.** A remediation approval binds to an immutable plan hash, expires
   and is consumed once. Audit records capture who requested, approved and executed what.
5. **Boring local development.** A modular monolith with one Python package, one image and
   Compose/kind-based local environments. No microservice or agent-framework overhead without a
   demonstrated need.
6. **No production-readiness claims without evidence.** README, status and test results state what
   has actually been executed and what remains planned.

## Foundation (Phase 1) implementation

```text
Client / orchestrator
        │  HTTP + optional X-Request-ID
        ▼
┌───────────────────────────────────────────────────────────┐
│ FastAPI app (create_app)                                  │
│                                                           │
│ RequestContextMiddleware  → validate/generate request ID  │
│                           → bind logging context          │
│                           → add X-Request-ID response     │
│                                                           │
│ /health                   → sanitized liveness alias      │
│ /health/live              → liveness response             │
│ /health/ready             → readiness checks              │
│ /docs, /openapi.json      → disabled in production        │
│ /redoc                    → never registered              │
│                                                           │
│ unhandled exception       → generic 500 + server-side log │
└───────────────────────────────────────────────────────────┘
        │
        ▼
Structured JSON logs to stdout (request_id, method, path, status, duration)
```

Implemented modules:

| Module | Responsibility |
|---|---|
| `core/config.py` | `AGENTIC_SRE_`-prefixed settings, validation, cache, production docs policy |
| `core/logging.py` | structlog + standard-library logging with JSON or console rendering |
| `api/app.py` | Application factory, lifespan, middleware, router registration, error handler |
| `api/middleware.py` | Request ID validation/generation, structlog context binding, request log |
| `api/routes/health.py` | `GET /health`, `GET /health/live`, `GET /health/ready` |
| `api/schemas/health.py` | Typed health response models |
| `api/main.py` | Local/container entrypoint via `python -m agentic_sre.api.main` |

There are no database, cache, Kubernetes, telemetry, LLM or remediation integrations in the Phase 1
foundation (historical statement; all of these exist in the tree as of 2026-12-28). Readiness in
Phase 1 contained only the `application` check; dependency checks were added with the integrations.

### Phase 1 request behavior

- Client-supplied `X-Request-ID` values are accepted only if they match `[A-Za-z0-9._-]{1,128}`.
  Otherwise a UUIDv4 is generated. The chosen value is returned in the response header.
- Structured logs include `request_id`, `method`, `path`, `status_code` and `duration_ms`.
  Request headers, cookies and bodies are not logged.
- Unhandled exceptions produce HTTP 500 with a fixed `internal_error` payload and request ID; the
  exception detail is logged server-side and is not returned to the caller.
- `GET /health` returns the sanitized liveness payload as a single-path health alias; it performs no
  dependency checks and exposes no additional data beyond the liveness response.
- In `production`, `/docs` and `/openapi.json` are not registered. Redoc is never registered in any
  environment; there is no `/redoc` route to enable or disable.

## Target system architecture

```text
Alertmanager webhook ──▶ API (auth, validation, dedupe, correlation)
                              │
                              ▼
                    PostgreSQL (incidents, evidence, plans,
                    approvals, executions, outbox, audit)
                              │ leased jobs via outbox
                              ▼
                  Worker / deterministic orchestrator
                  ├── Monitoring Agent       ── read K8s, Prometheus, Loki
                  ├── Investigation Agent    ── read evidence + LLM
                  ├── Remediation Planner    ── action catalog + LLM
                  ├── Validation Agent       ── read K8s, Prometheus
                  └── Reporting Agent        ── facts + LLM narrative
                              │
                     proposal + approval
                              │
                              ▼
                         Executor  ── allowlisted typed actions ──▶ Kubernetes
```

### Runtime roles

| Role | Entrypoint / package | Credentials | Writes |
|---|---|---|---|
| API | `api/` | PostgreSQL, webhook token, user OIDC for approvals | Database only |
| Worker | `workflow/` + most `agents/` | PostgreSQL, read-only Kubernetes SA, Prometheus, Loki, LLM | Database only |
| Executor | `agents/execution/` + `integrations/kubernetes/actions.py` | PostgreSQL, restricted Kubernetes SA | Allowlisted Kubernetes actions only |
| Dashboard | `dashboard/` | Same-origin session; no database or Kubernetes access | Via API only |

The API, worker and executor are designed to use the same image with different commands and
Kubernetes service accounts (Phase 10). **As of 2026-12-28 this separation is not implemented:**
local Compose runs the API, PostgreSQL and Redis (plus a one-shot migrator), and the deployed
single process together with one Kubernetes service account (`infrastructure/kubernetes/base/rbac.yaml`)
performs both API and executor duties.

### Agents

| Agent | Inputs | Outputs | Authority |
|---|---|---|---|
| Monitoring | Alert, time window, scope | Affected workloads, evidence bundle | Read-only |
| Investigation | Evidence IDs, runbook/playbook | Observations, hypotheses, missing evidence, next steps | Read-only; cannot invent facts |
| Remediation Planner | Incident, evidence, action catalog | Versioned, risk-classified proposal with rollback | Proposes only |
| Execution | Approved, hash-bound plan action | Execution result and resource state | Typed handlers only |
| Validation | Postconditions, Kubernetes/Prometheus checks | Resolved / not resolved / inconclusive | Read-only; escalates failure |
| Reporting | Audit timeline and facts | Incident report and recommendations | Narrative only; never blocks state transition |

Agent orchestration is deterministic Python code in `workflow/`; it is not delegated to an
autonomous multi-agent framework.

### Policy engine

The `policy_engine/` is a pure, versioned rule engine with explicit rule IDs. It receives a proposed
action, incident, actor, namespace policy, limits and mode, and returns `allow`, `require_approval`
or `deny`. Unknown actions and resources are denied by default. It is evaluated before submission.
**Re-evaluation immediately before execution is not implemented** (known gap: the executor
revalidates approval, plan hash and target state, but not a fresh policy decision). LLM reasoning
is not an input to authorization.

### Action catalog

| Action | Risk | Constraints | Rollback strategy |
|---|---|---|---|
| Read investigation / report | R0 | Read-only, scoped telemetry | Not applicable |
| Escalation notification | R1 | No cluster mutation | Not applicable |
| `restart_deployment` | R2 | Named Deployment, UID precheck, configured namespaces, approval | Validate; escalate on failure. Roll back only to a different known-healthy revision with separate approval |
| `scale_deployment` | R2 | Replicas within configured bounds, HPA conflict check, UID precheck, approval | Scale back to captured replica count through a new approved plan |
| `rollback_deployment` | R2 | Specific previously observed revision, approval | Roll forward to the revision active at approval if needed, with approval |
| Node drain, pod delete, exec, arbitrary patch, secret read | R3 | Not implemented; denied | Not applicable |

### Incident workflow (implemented in-process; outbox dispatch not implemented)

1. Alertmanager sends an authenticated webhook.
2. API validates and deduplicates the alert, then creates or updates an incident and an outbox job.
3. Worker claims the job and Monitoring Agent resolves affected resources.
4. Investigation Agent builds evidence from Kubernetes, Prometheus and Loki; deterministic findings
   are stored first.
5. LLM produces a schema-validated hypothesis citing evidence IDs, with deterministic fallback.
6. Remediation Planner proposes a plan from the action catalog.
7. Policy engine evaluates eligibility, scope, limits, mode and approval requirement.
8. When required, a human operator requests execution and a different human approver approves the
   exact plan hash.
9. Executor revalidates policy, approval and target identity, then invokes the typed handler.
10. Validation Agent evaluates postconditions using live signals.
11. Reporting Agent produces a grounded timeline and report.
12. Every transition, decision, approval and result is appended to the audit trail.

Failure at any step moves the workflow to an explicit failed, denied, inconclusive or escalated state.
It never silently claims success.

### Data model (implemented — note naming differences)

The 11 tables actually implemented in `persistence/models.py` as of 2026-12-28 are: `alerts`,
`incidents`, `evidence`, `investigations`, `policy_decisions`, `remediation_plans`, `approvals`,
`executions`, `execution_attempts`, `recovery_verifications` and `audit_events`. Migrations are
applied by `persistence/migrate.py` (not Alembic).

Earlier planning notes listed a target table set of `alerts`, `incidents`, `alert_events`,
`evidence`, `investigations`, `plans`, `plan_actions`, `policy_decisions`, `approvals`,
`executions`, `execution_attempts`, `validations`, `reports`, `audit_events` and `outbox_jobs`.
`alert_events`, `plans`, `plan_actions`, `validations`, `reports` and `outbox_jobs` do **not**
exist in the current tree; `remediation_plans` and `recovery_verifications` were added under
different names. Evidence is redacted and bounded before persistence; secrets from Kubernetes are
never collected.

Agent-run and execution records use the table names above rather than a separate "agent execution"
entity: `investigations` stores Investigation Agent runs and their evidence references, `executions`
groups the attempts for one approved plan action, `execution_attempts` records each executor
invocation, and `validations` and `reports` store Validation and Reporting agent runs. Where earlier
Phase 2 planning notes say "AgentExecution", they mean this `executions` / `execution_attempts`
pair; the table names in this section are authoritative for migrations (see
[`DECISIONS.md`](DECISIONS.md)).

### Integration boundaries

| Integration | Package | Direction | Notes |
|---|---|---|---|
| Kubernetes | `integrations/kubernetes/` | Read/write split | Read client for worker; write client only for executor mutation handlers |
| Prometheus | `integrations/prometheus/` | Read | Vetted query templates, timeouts, bounded ranges/results |
| Alertmanager | `integrations/alertmanager/` | Inbound webhook | Authentication, payload validation, fingerprints |
| Loki | `integrations/loki/` | Read | Scoped, bounded log queries; redaction before LLM |
| LLM | `integrations/llm/` | Outbound | Ollama default; OpenAI-compatible adapter; schema validation and fallback |

Note: `integrations/prometheus/` and `integrations/alertmanager/` remain planned in-code clients
(both packages are still empty placeholders). What exists today is external to the application:
the optional local Compose `monitoring` profile (Prometheus, Grafana, Alertmanager, node/Postgres/
Redis exporters) *consumes* the API's `/metrics` endpoint — see `docs/ARCHITECTURE_DEEP_DIVE.md`
"Observability" and `docs/DEPLOYMENT.md` §9.

## Reliability and observability direction

- Liveness reports process health; readiness checks only dependencies required to serve. A dependency
  outage must not make an otherwise diagnosable API unready for read-only incident access unless
  explicitly required.
- Agents and integration clients use strict timeouts, bounded retries with jitter and circuit
  breakers for external calls. Queue work uses leases and heartbeats.
- OpenTelemetry traces and platform Prometheus metrics are introduced with the first integrations.
- Proposed SLOs and measurement mechanisms are tracked in the implementation plan; no performance
  numbers are claimed before measurement.

## Deployment direction

- **Phase 1 local:** Python virtualenv or hardened Compose API service; read-only root filesystem,
  UID 10001, all capabilities dropped, bound to loopback.
- **Local (as of 2026-12-28):** hardened Compose stack (`api`, `postgres`, `redis`, one-shot
  migrator) plus a dedicated `kind-agentic-sre` kind cluster (namespace `agentic-sre-demo`) used by
  the demo and gated E2E tests. The existing `ai-autonomy-demo` cluster is unrelated and is never
  modified.
- **Kubernetes/RKE2-compatible:** Helm chart with separate service accounts, Role/RoleBindings,
  NetworkPolicies (requires a policy-capable CNI), PDBs, probes and resource limits. RKE2 verification
  is only claimed if actually performed.

## Repository dependency direction

```text
api/ ─┐
      ├──▶ domain/ ◀── workflow/ ──▶ agents/ ──▶ integrations/
      │                    │
      └──▶ core/           └──▶ persistence/ ──▶ PostgreSQL
policy_engine/ depends on domain contracts only
agents/execution/ is the only agent allowed to import Kubernetes mutation handlers
```

`domain/` holds shared typed records and state machines; `policy_engine/` does not import LLM
adapters. Architecture/integration tests in the tree enforce these boundaries (for example
`tests/integration/test_manifests.py` RBAC assertions).

## Related documents

- [Project status](PROJECT_STATUS.md)
- [Phase 1 acceptance report](PHASE_1_ACCEPTANCE_REPORT.md)
- [Phase acceptance record](PHASE_ACCEPTANCE.md)
- [Security model](SECURITY_MODEL.md)
- [Implementation plan](IMPLEMENTATION_PLAN.md)
- [Decision log](DECISIONS.md)
- [Architecture decision records](ADR/README.md)
