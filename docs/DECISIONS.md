# Decision Log

Architectural decisions with full context and consequences are recorded in [`ADR/`](ADR/README.md).
This log is the quick index plus smaller implementation decisions.

| ID | Decision | Status | Rationale | Implementation |
|---|---|---|---|---|
| ADR-0001 | Modular monolith with role-separated API, worker and executor processes | Accepted | Independent testability and least privilege without microservice overhead | Package layout and API/workflow/executor code exist (audited 2026-12-28); separate worker/executor **processes** still planned — one process/one service account holds both roles today |
| ADR-0002 | Evidence-first AI; deterministic policy and typed execution | Accepted | Untrusted logs/model output cannot authorize or execute changes | Implemented (LLM adapters, evidence, policy engine, typed handlers) as of 2026-12-28; policy re-evaluation at execution time not implemented |
| ADR-0003 | PostgreSQL source of truth; Redis non-authoritative | Accepted | Durable incidents, approvals and audit survive cache loss | Persistence implemented (2026-12-28); outbox/leased-job dispatch and rate-limit fast paths not implemented |
| ADR-0004 | Immutable plans, hash-bound single-use approvals, allowlisted actions | Accepted | Prevents scope drift, replay and unsafe automation | Implemented (2026-12-28); dry-run and rate limits explicitly **not implemented**; approval decision write not atomic (W2) |
| ADR-0005 | FastAPI, typed settings, structlog and module entrypoint | Accepted | Simple typed foundation, testable without external services; works in paths with spaces | Implemented Phase 1 |

## Implementation decisions — Phase 1

| Decision | Rationale | Consequence |
|---|---|---|
| Use `python -m agentic_sre.api.main` instead of a generated console script | The local repository path contains spaces/non-ASCII characters, which breaks pip/poetry script shebangs | Makefile, Dockerfile and README use module execution; no runtime console script |
| Use `httpx2` as the dev test client dependency | Current Starlette TestClient deprecates the older `httpx` fallback and emits a warning | Clean test run; `httpx2` is only a dev dependency |
| Keep Phase 1 free of database/Redis settings and credentials | Avoids unused configuration and a false impression that persistence exists | Compose starts only the API; Phase 2 adds backing services and secrets policy |
| Use a single root logging pipeline through `ProcessorFormatter` | Uvicorn and application logs share JSON format and correlation fields | Contextvar fields appear for request-scoped logs; request bodies/headers are not logged |
| Disable interactive API docs in production | Reduces exposed surface and schema disclosure in locked-down environments | Explicit environment override needed if production docs are required |
| Use one `Settings` instance stored on `app.state` | Tests can inject settings through `create_app`; routes avoid global lookups | App factory is the composition root |
| Keep package directories for planned layers as empty package markers | Establishes agreed structure without adding placeholder logic | Coverage measures only implemented `api` and `core` packages in Phase 1 |
| Use `poetry install --no-root` plus `pip install --no-deps .` in image build | Runtime dependencies come from the lock file while the project itself is installed non-editably | Runtime image contains application code without source-tree dependency |
| Publish Compose API port on loopback only | Secure local default; container API binds `0.0.0.0` internally | External exposure requires an explicit deployment/ingress decision |
| Health endpoints unauthenticated but minimal | Kubernetes probes need unauthenticated access; payload contains only static service/version/status | Version disclosure accepted for local/probe use; restrict probe path if needed |
| No production readiness claim | Only foundation/health functionality exists | Later phases must add measured evidence before stronger claims |
| Use project-local OpenCode Markdown agents with a primary orchestrator and scoped specialist subagents | Installed OpenCode v2.6.7 supports native subagents and ordered permissions; the user requested separation of duties | Roles and path/shell scopes live in `.opencode/`; see [AGENT_WORKFLOW.md](AGENT_WORKFLOW.md) |
| Add `GET /health` as a sanitized alias of liveness | A single health path is required for callers and probes that do not use `/health/live`; the payload is the existing static status/service/version response | `/health`, `/health/live` and `/health/ready` all exist for Phase 1; the alias adds no dependency checks and no new data. Implemented in Phase 1 |
| Never register Redoc; keep only `/docs` and `/openapi.json` optional | Redoc would be a second interactive surface with no Phase 1 requirement; removing it is simpler and cannot be misconfigured | `redoc_url=None` unconditionally, so `/redoc` never exists; only `/docs` and `/openapi.json` are gated by `AGENTIC_SRE_ENVIRONMENT != "production"`. Implemented in Phase 1 |
| Expose the published host port through the Compose-only variable `AGENTIC_SRE_HOST_PORT` | Loopback hosting needs an escape hatch when port 8000 is already bound, without changing the application `Settings` or the container's internal port | Compose interpolates the published port (default `8000`); the application config is unchanged and the variable is documented in README as Compose-only. Implemented in Phase 1 |
| Make `.opencode/**` human-maintained with global egress and credential-path denies in `.opencode/opencode.jsonc` | Agent role files are the guardrail source of truth and must not be loosened by an agent; repository-scoped work does not need web access or credential files | Global rules deny `webfetch`, `websearch`, `skill`, `.opencode/**` edits, `.env`/`.env.*` reads and edits (`.env.example` allowed) and `*.pem`, `*.key`, `*id_rsa*`, `*kubeconfig*`, `**/.kube/**` reads; changes require a human edit plus `opencode debug agents`. Implemented in Phase 1 (tool guardrails, not an OS sandbox) |
| Retain the documented directory layout with `.gitkeep` placeholders | Git does not track empty directories, so the layout in README and ARCHITECTURE would disappear after the first clone | `automation/`, `dashboard/`, `docker/`, `infrastructure/`, `jenkins/shared-library/` and the future `tests/` directories hold placeholders; Python packages already hold `__init__.py` markers. Implemented in Phase 1 |
| Exclude local env files and tool state in `.dockerignore` | `.env` can hold local overrides or secrets and must never enter the image build context; docs, tests and tool configuration are not needed at runtime | `.dockerignore` excludes `.env`, `.env.*`, `.opencode`, `.DS_Store`, Python caches and coverage output in addition to tests, docs and deployment placeholders. Implemented in Phase 1 |

## Planning decisions — Phase 2 (corrected 2026-12-28: persistence IS implemented; the old "not implemented" label was stale)

| Decision | Rationale | Consequence |
|---|---|---|
| Use the architecture data-model table names for agent and execution records; no separate `AgentExecution` entity | [ARCHITECTURE.md](ARCHITECTURE.md) already models an Investigation Agent run as `investigations`, one approved plan action as `executions` and each executor invocation as `execution_attempts`, with `validations` and `reports` for the other agent runs; a parallel "AgentExecution" table would duplicate that structure | **Implemented (2026-12-28):** `investigations`, `executions` and `execution_attempts` exist in `persistence/models.py`; `validations` and `reports` were not created — recovery results live in `recovery_verifications`, and plans are `remediation_plans`. Earlier planning notes that said "AgentExecution" refer to the `executions` / `execution_attempts` pair. |

## Open decisions for later phases

- OIDC provider and token/session implementation details (Phase 7/9).
- Redis usage boundary and exact rate-limit algorithm after persistence is implemented (Phase 2+).
- Lightweight local observability profile and kind cluster resource budget (Phase 3/10).
- Whether OPA becomes worthwhile once policy consumers multiply; v1 remains deterministic Python.

## Decisions — 2026-12-28 (completion audit follow-ups)

| ID | Decision | Status | Rationale | Implementation |
|---|---|---|---|---|
| D-2026-12-28-a | **M-1 redaction compound-key fix accepted for implementation** | Accepted — in progress | Redaction misses compound keys (finding M-1 from the Security review); sensitive data could persist unredacted | Fix in progress as of 2026-12-28; not yet verified complete |
| D-2026-12-28-b | **M-2 documentation reconciliation performed** | Done (2026-12-28) | Status/test/security/ADR docs contained stale claims that contradicted the shipped tree (planned/not-started wording, 224/92.67% figures, Phase-1-only security status, stale ADR implementation notes) | `docs/ARCHITECTURE.md`, `docs/PROJECT_STATUS.md`, `docs/TEST_RESULTS.md`, `docs/DEMO_AND_E2E.md`, `docs/SECURITY_REVIEW_PHASE_2.md`, `docs/PHASE_2_ACCEPTANCE_REPORT.md`, `docs/ARCHITECTURE_REVIEW_PHASE_2.md`, ADR-0001–0004, this log, `docs/PHASE_ACCEPTANCE.md`, `docs/PHASE_1_ACCEPTANCE_REPORT.md`. `docs/SECURITY_MODEL.md` could not be edited by the architect (permission scope) — handed off |
| D-2026-12-28-c | **`docs/THREAT_MODEL.md` explicitly DEFERRED** | Open deliverable | Threat content currently lives in `docs/SECURITY_MODEL.md` ("Threat summary" section); a standalone threat model is not yet written | Deferred, not dropped — remains an open deliverable to be produced by security-engineer |
| D-2026-12-28-d | **Accepted residual risks for local/disposable scope** | Accepted | (1) Dev-token trust boundary: development bearer tokens with a non-loopback explicit opt-in are acceptable outside production; (2) no Kubernetes NetworkPolicy (deferred to Phase 10; kind's default CNI does not enforce policies); (3) local SQLite audit guarantees in kind — the append-only trigger is proven only on PostgreSQL, SQLite runs are the disposable local default | Accepted for the local/disposable environment only; all three must be revisited before any production use |
| D-2026-12-28-e | **Follow-up backlog and pre-production requirements recorded** | Open | Known weaknesses from the audit must be tracked rather than silently fixed: **W1** no stuck-`running` execution reaper; **W2** non-atomic approval decision write; **W3** external I/O inside transactions; **W4** no incident state machine; **W5** no evidence recency re-check at execution; **W6** O(n) audit verify; **W7** self-approval is username-equality only. Pre-production requirements: **L-1** rate limiting; **L-4** SQLite-in-kind audit limitation; **L-8** CI scope gaps (no trivy fs/config gate in pipeline, SAST only covers `src/`, gitleaks `--no-git`, shared library `@main`) | Open — none of W1–W7 or L-1/L-4/L-8 are implemented as of 2026-12-28 |
