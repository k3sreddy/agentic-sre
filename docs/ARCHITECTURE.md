# Architecture

## Status and scope

**Phase 1 is implemented:** project foundation, typed configuration, structured logging, request
correlation, health API (`/health`, `/health/live`, `/health/ready`), safe error handling, hardened
container image and local Compose service.

All investigation, Kubernetes, LLM, persistence, approval, execution and dashboard functionality in
this document is **planned** and is not present in the Phase 1 codebase. Planned sections exist to
constrain later phases and make trade-offs reviewable.

## Design principles

1. **Deterministic control plane, AI-assisted analysis.** Agents collect facts and produce
   schema-validated outputs. Policy, state transitions, authorization and execution are deterministic
   code, never LLM decisions.
2. **Least privilege by process.** The API has no Kubernetes credentials; the read-only worker has
   no write permissions; only the executor can mutate allowlisted resources, and it has no LLM access.
3. **Durable state before side effects.** PostgreSQL is the source of truth. Work is dispatched
   through an outbox and leases so retries cannot silently lose or duplicate actions.
4. **Explicit approval and audit.** A remediation approval binds to an immutable plan hash, expires
   and is consumed once. Audit records capture who requested, approved and executed what.
5. **Boring local development.** A modular monolith with one Python package, one image and
   Compose/kind-based local environments. No microservice or agent-framework overhead without a
   demonstrated need.
6. **No production-readiness claims without evidence.** README, status and test results state what
   has actually been executed and what remains planned.

## Phase 1 implementation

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

There are no database, cache, Kubernetes, telemetry, LLM or remediation integrations in Phase 1.
Readiness therefore contains only the `application` check; it will gain dependency checks when those
dependencies exist.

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

The API, worker and executor use the same image with different commands and Kubernetes service
accounts (Phase 10). Local Compose starts only the API in Phase 1; worker and executor roles arrive
with their phases.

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
or `deny`. Unknown actions and resources are denied by default. It is evaluated before submission and
again immediately before execution. LLM reasoning is not an input to authorization.

### Action catalog

| Action | Risk | Constraints | Rollback strategy |
|---|---|---|---|
| Read investigation / report | R0 | Read-only, scoped telemetry | Not applicable |
| Escalation notification | R1 | No cluster mutation | Not applicable |
| `restart_deployment` | R2 | Named Deployment, UID precheck, configured namespaces, approval | Validate; escalate on failure. Roll back only to a different known-healthy revision with separate approval |
| `scale_deployment` | R2 | Replicas within configured bounds, HPA conflict check, UID precheck, approval | Scale back to captured replica count through a new approved plan |
| `rollback_deployment` | R2 | Specific previously observed revision, approval | Roll forward to the revision active at approval if needed, with approval |
| Node drain, pod delete, exec, arbitrary patch, secret read | R3 | Not implemented; denied | Not applicable |

### Incident workflow (planned)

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

### Data model (planned)

Core tables: `alerts`, `incidents`, `alert_events`, `evidence`, `investigations`, `plans`,
`plan_actions`, `policy_decisions`, `approvals`, `executions`, `execution_attempts`, `validations`,
`reports`, `audit_events` and `outbox_jobs`. The relational model and migrations are introduced in
Phase 2. Evidence is redacted and bounded before persistence; secrets from Kubernetes are never
collected.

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
- **Later local:** PostgreSQL/Redis and observability profiles, plus a dedicated `agentic-sre-dev`
  kind cluster for Kubernetes integration tests. The existing `ai-autonomy-demo` cluster is unrelated
  and is never modified.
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

`domain/` will hold shared typed records and state machines; `policy_engine/` must not import LLM
adapters. Architecture tests in later phases will enforce these boundaries.

## Related documents

- [Project status](PROJECT_STATUS.md)
- [Phase 1 acceptance report](PHASE_1_ACCEPTANCE_REPORT.md)
- [Phase acceptance record](PHASE_ACCEPTANCE.md)
- [Security model](SECURITY_MODEL.md)
- [Implementation plan](IMPLEMENTATION_PLAN.md)
- [Decision log](DECISIONS.md)
- [Architecture decision records](ADR/README.md)
