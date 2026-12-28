# Codebase Guide

## Purpose and scope

A repository-structure and source walkthrough for engineers joining the project: what each module
is, the real symbols inside it, how modules call each other, what to watch from a security
perspective, and which tests cover it. Every description below was read from the files cited; no
behavior is claimed that is not in the tree. Companion documents: [`ARCHITECTURE_DEEP_DIVE.md`](ARCHITECTURE_DEEP_DIVE.md)
(component/data-flow detail), [`API_REFERENCE.md`](API_REFERENCE.md) (endpoint tables),
[`OPERATOR_RUNBOOK.md`](OPERATOR_RUNBOOK.md) and [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md)
(operations), [`SECURITY_AND_GOVERNANCE_GUIDE.md`](SECURITY_AND_GOVERNANCE_GUIDE.md) (security).

## Top-level layout

| Path | Purpose |
|---|---|
| `src/agentic_sre/` | The single Python package (Poetry `packages = [{include = "agentic_sre", from = "src"}]`) |
| `tests/` | 18 test modules + `conftest.py`, grouped by area (`unit/`, `api/`, `security/`, `policy/`, `execution/`, `recovery/`, `integration/`, `e2e/`) |
| `infrastructure/` | Kubernetes manifests: `kubernetes/base/{namespace,rbac,api}.yaml`, `kubernetes/demo/workloads.yaml` |
| `docs/` | Architecture, security, deployment, acceptance, demo and ADR documentation (including this file) |
| `scripts/` | `run_kind_demo.sh` (kind demo end-to-end), `validate_jenkinsfile.py` (static Jenkinsfile validation) |
| `jenkins/` | Shared-library steps: `jenkins/shared-library/vars/buildAndScanImage.groovy`, `runPythonQualityChecks.groovy` |
| `dashboard/` | `dashboard/index.html` — standalone copy of the dashboard shell (mirrored in `src/agentic_sre/api/dashboard_html.py`) |
| `demo-data/` | Per-scenario SQLite databases written by `demonstration.py` (e.g. `happy_path_kind_recovery.db`, `policy_denial.db`, `execution_timeout.db`) |
| `demonstration.py` | 13-scenario end-to-end demo harness (repo root) |
| `docker-compose.yml` | Local stack: `postgres:16-alpine`, `redis:7-alpine`, hardened `api` with migration-on-start |
| `Dockerfile` | Multi-stage build (builder `python:3.14-slim` + runtime, UID 10001, healthcheck on `/health/live`) |
| `Makefile` | `install`, `format`, `lint`, `typecheck`, `test`, `check`, `run`, `up`, `down`, `logs` |
| `Jenkinsfile` | Declarative CI pipeline (quality checks, scans, image build, manifest validation) |
| `pyproject.toml` / `poetry.lock` / `poetry.toml` | Dependencies, ruff/mypy/pytest configuration (`virtualenvs.in-project = true`) |
| `.opencode/` | OpenCode agent definitions and guardrails (see [`AGENT_WORKFLOW.md`](AGENT_WORKFLOW.md)) |
| `.pre-commit-config.yaml` | Hooks: large-file/merge/yaml/private-key checks plus local `ruff check`, `ruff format --check`, `mypy src` |
| `automation/` | Reserved empty directories (`scripts/`, `ansible/`) containing only `.gitkeep` — no automation implemented |

## Source walkthrough (`src/agentic_sre/`)

Dependency direction in practice: `api/` → `workflow/` → (`policy/`, `llm/`, `execution/`,
`recovery/`, `persistence/`, `audit.py`) → `core/`. `core/` and `persistence/models.py` are imported
widely; nothing in `policy/` imports `llm/`.

### `api/app.py` — application factory

- **Purpose:** builds the FastAPI app and wires every collaborator.
- **Key symbols:** `create_app(settings=None, *, database=None, gateway=None, provider=None)`,
  `lifespan(app)`, exception handlers for `ServiceError`, `StarletteHTTPException`,
  `RequestValidationError` and bare `Exception`.
- **Inputs/outputs:** `Settings` (+ optional injected `Database`, `KubernetesGateway`,
  `LLMProvider`) → configured `FastAPI` instance with `app.state.{settings,db,gateway,provider,service,identities,auth_config_error}`.
- **Interactions:** calls `configure_logging`, `build_provider`, `Database(...)`,
  `LazyKubernetesGateway(...)`, `RemediationService(...)`, `load_app_identities`, adds
  `RequestContextMiddleware`, registers the `health`/`workflow`/`observability` routers.
- **Behavior notes:** schema auto-create only when `auto_create_schema`; docs URLs disabled in
  production (`docs_enabled`), `/redoc` never registered; built-in dev tokens on a non-loopback bind
  require `AGENTIC_SRE_ALLOW_DEV_TOKENS_ON_NON_LOOPBACK=true` or auth is marked misconfigured;
  unhandled exceptions return a fixed `internal_error` payload with the request ID and log
  server-side only.
- **Security:** error responses never leak exception details; auth configuration errors defer to
  request time as 503 rather than crashing startup.
- **Tests:** `tests/api/test_health.py`, `tests/api/test_auth.py`,
  `tests/security/test_request_context.py`, `tests/api/test_workflow_api.py`.

### `api/auth.py` — authentication/authorization dependencies

- **Key symbols:** `load_app_identities(environment, auth_tokens, dev_enabled)` (returns
  `(identities, error)` without raising), `get_current_identity(request, authorization)`,
  `require_roles(*roles)`.
- **Behavior:** parses `Authorization: Bearer …`, compares with `hmac.compare_digest` against the
  loaded token map; missing/invalid → 401 with `WWW-Authenticate: Bearer`; misconfigured auth → 503;
  role miss → 403 `role required: one of …`.
- **Security:** constant-time token comparison; no token logging anywhere in the file.
- **Tests:** `tests/api/test_auth.py` (22 cases), `tests/unit/test_security.py`.

### `api/middleware.py` — correlation IDs, request logs, HTTP metrics

- **Key symbols:** `RequestContextMiddleware`, `REQUEST_ID_HEADER` (`X-Request-ID`),
  `CORRELATION_ID_HEADER` (`X-Correlation-ID`), `correlation_context(request)`.
- **Behavior:** validates inbound IDs against `^[A-Za-z0-9._-]{1,128}$` else generates UUIDv4;
  binds `request_id`, `correlation_id`, `method`, `path` to structlog contextvars; echoes both
  headers on responses; in `finally` records `agentic_sre_http_requests_total` (labels use the
  **route template**, falling back to `unmatched`) and `agentic_sre_http_request_duration_seconds`,
  then logs `http.request.completed`.
- **Security:** headers/bodies/cookies are never logged; contextvars cleared per request.
- **Tests:** `tests/security/test_request_context.py`, `tests/api/test_auth.py::test_metrics_use_route_template_for_unmatched_paths`.

### `api/routes/workflow.py` — the `/api/v1` workflow API

- **Key symbols:** router with role constants `READ_ROLES`, `OPERATE_ROLES` (`operator`, `admin`),
  `APPROVE_ROLES` (`approver`, `admin`) and their `Depends(...)`; endpoints for alerts, incidents,
  evidence, investigations, policy decisions, plans, approval requests/decisions, executions,
  recovery verifications, audit and dashboard views.
- **Interaction:** every handler is a thin adapter: resolve `RemediationService` from
  `request.app.state.service`, decode the Pydantic payload from `api/schemas/workflow.py`, call the
  service method with `actor=identity.username`, return the serialized dict.
- **Tests:** `tests/api/test_workflow_api.py` (26), `tests/api/test_auth.py` (role matrix),
  `tests/api/test_regressions.py`. **Endpoint tables live in [`API_REFERENCE.md`](API_REFERENCE.md).**

### `api/routes/health.py` — liveness/readiness

- **Key symbols:** `GET /health` (sanitized alias), `GET /health/live`, `GET /health/ready`,
  `_redis_ready(url)`.
- **Behavior:** readiness checks `application` always; `database` (via `db.ping()`) when the URL is
  not in-memory SQLite; `redis` when `AGENTIC_SRE_REDIS_URL` is set (1 s socket timeouts, `PING`).
  Any non-`ok` check ⇒ HTTP 503 with `status="degraded"`.
- **Security:** no dependency details or URLs are exposed in the response.
- **Tests:** `tests/api/test_health.py`.

### `api/routes/observability.py` — metrics and dashboard shell

- **Key symbols:** `GET /metrics` (any read role; Prometheus text from `get_metrics_registry().render()`),
  `GET /dashboard` (unauthenticated HTML shell with `Cache-Control: no-store`,
  `X-Content-Type-Options: nosniff`, CSP `default-src 'self'; script-src 'unsafe-inline'; …`).
- **Tests:** `tests/api/test_workflow_api.py::test_dashboard_html_shell_and_metrics_endpoint`,
  `tests/unit/test_metrics.py`.

### `api/main.py` — console entrypoint

- `get_settings()` + `create_app(settings)` at import time; `run()` starts
  `uvicorn.run(app, host, port, log_level, log_config=None, access_log=False)` — access logging is
  disabled because `RequestContextMiddleware` already emits structured request logs.
- Invoked as `python -m agentic_sre.api.main` (Makefile `run`, Compose `command`, `Dockerfile CMD`).

### `api/schemas/` and `api/dashboard_html.py`

- `schemas/workflow.py`: `AlertCreate`, `PolicyEvaluationCreate`, `ApprovalCreate`,
  `ApprovalDecisionCreate`, `ExecutionCreate`, `RecoveryVerificationCreate` — all `extra="forbid"`
  with explicit length/range bounds (e.g. `ttl_seconds` 1–86400).
- `schemas/health.py`: `HealthResponse`, `ReadinessResponse`.
- `dashboard_html.py`: `DASHBOARD_HTML`, the embedded single-file dashboard (token prompt stored in
  `sessionStorage`, fetches `/api/v1/dashboard/overview` and `/api/v1/dashboard/incidents/{id}`).
  Mirrored at `dashboard/index.html` and `src/agentic_sre/api/static/dashboard.html`.

### `core/config.py` — settings

- **Key symbols:** `Settings(BaseSettings)` with `env_prefix="AGENTIC_SRE_"`, `.env` file support,
  `extra="ignore"`, `frozen=True`; `get_settings()` (process-wide `lru_cache`); properties
  `docs_enabled`, `namespace_list`.
- **Groups:** app/log; persistence (`database_url` default `sqlite:///:memory:`, `auto_create_schema`,
  `redis_url`); auth (`auth_tokens`, `dev_tokens_enabled`,
  `allow_dev_tokens_on_non_loopback`); LLM (`llm_provider` ∈ `ollama|fake|none`, `ollama_base_url`,
  `ollama_model`, `llm_timeout_seconds`, `llm_max_retries`); executor scope (`allowed_namespaces`
  default `agentic-sre-demo`, kubeconfig/context, `execution_timeout_seconds`,
  `execution_max_retries`); lifecycle (`plan_ttl_seconds` 86400, `approval_ttl_seconds` 3600);
  `metrics_enabled`.
- **Security:** all defaults are local-only (loopback bind, in-memory SQLite, no external
  dependencies); validators normalize environment/log level; invalid ports/environments rejected by
  Pydantic.
- **Tests:** `tests/unit/test_config.py` (8).

### `core/redaction.py` — secret redaction

- **Key symbols:** `REDACTED`, `is_sensitive_key(key)`, `redact_text(value)`,
  `redact_structure(value)`.
- **Behavior:** sensitive-key fragments (`password`, `secret`, `token`, `api_key`, `credential`,
  `cookie`, …) redact whole values; text patterns mask bearer tokens, quoted/bare `key=value` and
  `key: value` pairs (including compound/camelCase keys) and credential prefixes
  (`ghp_…`, `sk-…`, `AKIA…`); `redact_structure` recurses dicts/lists/tuples.
- **Used by:** logging processor (`core/logging.py`), alert/evidence ingestion, audit `details`,
  execution error/output persistence, LLM prompt preparation.
- **Tests:** `tests/unit/test_redaction.py` (19), plus API-level assertions
  (`test_secrets_are_redacted_in_evidence_and_audit`, `test_alert_secret_payloads_are_redacted_before_persistence`).

### `core/security.py` — identities and prompt-injection handling

- **Key symbols:** `ROLES = ("viewer", "operator", "approver", "admin")`, `DEV_TOKEN_IDENTITIES`
  (the four documented `local-dev-*-token` values), `Identity` (frozen dataclass with
  `has_role(*roles)`), `load_identities(environment, auth_tokens, dev_enabled)`,
  `detect_prompt_injection(text)`, `neutralize_evidence_text(text, max_length)`.
- **Behavior:** explicit `AGENTIC_SRE_AUTH_TOKENS` JSON takes precedence; production without it
  raises (surfaced as 503 by `api/auth.py`); dev tokens load only outside production when enabled.
  Fifteen injection heuristics (`"ignore all previous instructions"`, `"bypass approval"`,
  `"execute kubectl"`, …) are detected in evidence and replaced with `[REDACTED_INSTRUCTION]`.
- **Tests:** `tests/unit/test_security.py` (20).

### `core/logging.py` — structured logging

- **Key symbols:** `configure_logging(level, *, json_logs, stream)`, `redact_processor`.
- **Behavior:** single pipeline shared by stdlib and structlog (contextvars → level → logger name →
  UTC ISO timestamp → redaction → JSON or console renderer); root handlers replaced safely;
  stdout-capturable for tests.
- **Tests:** `tests/unit/test_logging.py` (2), `tests/conftest.py::log_sink`.

### `core/metrics.py` — Prometheus-compatible registry

- **Key symbols:** `MetricsRegistry` (`increment`, `set_gauge`, `observe`, `value`, `render`,
  `reset`), `get_metrics_registry()` singleton, metric-name constants
  (`METRIC_HTTP_REQUESTS`, `METRIC_AGENT_EXECUTIONS`, `METRIC_LLM_INVOCATIONS`,
  `METRIC_LLM_DURATION`, `METRIC_POLICY_EVALUATIONS`, `METRIC_APPROVALS`, `METRIC_EXECUTIONS`,
  `METRIC_RECOVERY`, `METRIC_PROMPT_INJECTIONS`, `METRIC_AUDIT_CHAIN`, `METRIC_HTTP_DURATION`).
- **Behavior:** thread-safe, dependency-free counters/gauges/summaries with label escaping and
  bounded cardinality by caller convention.
- **Tests:** `tests/unit/test_metrics.py` (4).

### `workflow/service.py` — lifecycle orchestration (the heart of the system)

- **Key symbols:** `RemediationService` with `ingest_alert`, `collect_evidence`, `investigate`,
  `evaluate_policy`, `request_approval`, `decide_approval`, `execute_plan`, `verify_recovery`;
  read helpers (`list_*`, `get_*`, `dashboard_overview`, `verify_audit`, `list_audit`); serializers
  (`serialize_alert` … `serialize_audit`); `AlertPayload`; `infer_scenario`; error classes
  `ServiceError`/`NotFoundError`/`ConflictError`/`ForbiddenError`/`ValidationError`;
  `_verify_plan_row`.
- **Inputs/outputs:** each mutator takes an `actor` (authenticated username) and returns serialized
  dicts; all persistence happens inside `Database.session()` context managers (commit/rollback).
- **Interactions:** `policy/` (evaluate/build/hash), `llm/` (`InvestigationService`),
  `execution/` (`RemediationExecutor`), `recovery/` (`RecoveryVerifier`), `persistence/models.py`,
  `audit.py`, `core/metrics.py`, `core/redaction.py`.
- **Security invariants enforced here:** single-use approval claim executed as a conditional
  `UPDATE` before any cluster mutation; self-approval forbidden; plan hash re-verified at approval
  request/decision/execution; namespace allowlist gating for evidence collection; redaction of
  stored evidence, audit details and execution errors.
- **Tests:** `tests/api/test_workflow_api.py` (26), `tests/api/test_regressions.py` (3),
  `tests/e2e/test_kind_e2e.py`, `demonstration.py`.

### `policy/__init__.py` — deterministic policy engine and planning

- **Key symbols:** `POLICY_VERSION`, `RiskLevel`, `DecisionOutcome`, `ActionType`,
  `ALLOWLISTED_ACTIONS`, `ScenarioDefinition`, `SCENARIOS` (7 entries), `EvidenceSnapshot`,
  `PolicyInput`, `PolicyDecision`, `PolicyEngine.evaluate`, `validate_action_parameters`,
  `parse_memory_mi`, `parse_cpu_millicores`, `default_parameters_for_action`, `plan_hash_payload`,
  `compute_plan_hash`, `RemediationPlan` (`hash_payload`, `verify_hash`, `is_expired`),
  `build_plan`; bound constants (`MEMORY_MIN_MI` 16 … `REPLICAS_MAX` 5).
- **Behavior:** eight preconditions, unknown-scenario/precondition-failure default deny, parameter
  bounds, SHA-256 plan hashing. LLM output is never an input.
- **Tests:** `tests/policy/test_policy.py` (55 — the largest suite).

### `execution/executor.py` — allowlisted remediation executor

- **Key symbols:** `ExecutablePlan`, `AttemptRecord`, `ExecutionResult`,
  `RemediationExecutor.validate_scope/execute/_perform`, handlers `_restart_deployment`,
  `_rollback_deployment`, `_update_resource_limits`, `_scale_deployment`.
- **Behavior:** scope validation → UID drift precheck → typed handler dispatch → bounded
  timeout/retry loop producing per-attempt records; final status `succeeded|failed|timeout`.
- **Security:** refuses plans with no `target_uid`, unknown actions, out-of-scope namespaces,
  invalid DNS names and out-of-bounds parameters — all before patching.
- **Tests:** `tests/execution/test_executor.py` (27).

### `execution/k8s.py` — Kubernetes gateway

- **Key symbols:** `K8sError`, `KubernetesUnavailableError`, `KubernetesActionError(retryable=…)`,
  `KubernetesGateway` (Protocol, 7 methods), `UnavailableGateway`, `KubernetesClientGateway`
  (`from_kubeconfig`, `_call` HTTP-status mapping), `LazyKubernetesGateway` (thread-safe lazy init).
- **Interactions:** used by `workflow/service.py` (evidence reads), `execution/executor.py`
  (mutations), `recovery/verifier.py` (verification reads), `create_app` (wiring).
- **Security:** 4xx responses become non-retryable `KubernetesActionError`; timeouts and 5xx/429
  become `KubernetesUnavailableError`; per-call `_request_timeout`.
- **Tests:** `tests/execution/test_executor.py` (gateway error mapping, lazy gateway cases).

### `recovery/verifier.py` — independent recovery verification

- **Key symbols:** `RecoveryStatus` (4 outcomes), `CheckResult`, `VerificationOutcome`,
  `VerificationTarget`, `classify_recovery`, `RecoveryVerifier.verify` +
  `_check_deployment_rollout`, `_check_pod_readiness`, `_check_resource_health`,
  `_check_service_availability`, `_check_pvc_capacity`.
- **Behavior:** five fresh read-only checks; inapplicable checks excluded from classification;
  exceptions become `verification_failed` per check; empty deployment selectors never degrade into
  "list every pod".
- **Tests:** `tests/recovery/test_recovery.py` (20).

### `llm/` — providers and investigation

- `llm/providers.py`: `LLMProvider` Protocol, `OllamaProvider` (bounded retries, typed errors),
  `FakeProvider` (7 modes), `build_provider`, error types, `EVIDENCE_START`/`EVIDENCE_END`
  delimiters.
- `llm/investigation.py`: `SYSTEM_PROMPT`, `PROMPT_VERSION`, `HypothesisOutput` (Pydantic),
  `EvidenceInput`, `InvestigationOutcome`, `baseline_hypothesis`, `build_messages`,
  `InvestigationService.investigate` + `_failure`.
- **Security:** evidence neutralization + redaction before prompt assembly; injection detection
  metric/flag; strict schema validation; citation-subset enforcement; deterministic baseline
  fallback for every failure mode.
- **Tests:** `tests/unit/test_llm.py` (22).

### `persistence/` — models, session management, migrations

- `models.py`: `Base` + the 11 ORM classes documented in
  [`ARCHITECTURE_DEEP_DIVE.md`](ARCHITECTURE_DEEP_DIVE.md#database-schema-and-relationships).
- `db.py`: `Database` (engine creation with SQLite special-casing, `session()` context manager,
  `create_all`, `ping`, `dispose`).
- `migrate.py`: `MIGRATION_VERSIONS = ("0001_initial", "0002_audit_append_only")`, `upgrade`,
  `status`, `downgrade`, `main` CLI; PostgreSQL append-only trigger SQL
  (`_PG_TRIGGER_SQL`) applied only on the `postgresql` dialect.
- **Tests:** `tests/integration/test_migrations.py` (4; the trigger test is skipped unless
  `AGENTIC_SRE_TEST_POSTGRES_URL` is set).

### `audit.py` — hash-chained audit trail

- **Key symbols:** `GENESIS_HASH`, `compute_event_hash`, `append_audit_event` (takes
  `pg_advisory_xact_lock` on PostgreSQL before reading the chain head), `AuditChainResult`,
  `verify_audit_chain`.
- **Security:** details redacted before hashing; mutation/deletion detection documented; tail
  truncation explicitly out of scope without an external anchor.
- **Tests:** `tests/unit/test_audit.py` (5), `tests/api/test_workflow_api.py::test_audit_chain_tampering_is_detected_over_api`.

### Placeholder packages (state honestly)

These packages exist but contain **only empty `__init__.py` files** — no classes, no functions, and
no imports anywhere in `src/`, `tests/` or `scripts/` (verified by repository-wide grep):

| Package | Reserved for (per `ARCHITECTURE.md`) | Actual content |
|---|---|---|
| `src/agentic_sre/agents/` (`monitoring`, `investigation`, `remediation`, `validation`, `execution`, `reporting`) | the six target-state agents | empty `__init__.py` files |
| `src/agentic_sre/integrations/` (`kubernetes`, `prometheus`, `alertmanager`, `loki`, `llm`) | integration clients | empty `__init__.py` files |
| `src/agentic_sre/domain/` | shared typed records and state machines | empty `__init__.py` |
| `src/agentic_sre/policy_engine/` | earlier name for the policy engine | empty `__init__.py` (the live engine is `policy/`) |

The working equivalents live in `workflow/`, `policy/`, `execution/`, `recovery/`, `llm/` and
`persistence/`. Do not import from the placeholder packages.

## `demonstration.py` (repo root) — demo harness

- **Purpose:** runs the full lifecycle through the **real HTTP API** using FastAPI's `TestClient`
  and writes `docs/demo-results.json`.
- **Key symbols:** `ScenarioResult`, `expect`/`expect_status`, `_settings` (SQLite per scenario,
  `llm_provider="fake"`, `kube_context` from `AGENTIC_SRE_DEMO_CONTEXT`, default `kind-agentic-sre`),
  `_prepare` (alert → evidence → investigate → evaluate-policy), `_request_and_approve`,
  `_wait_for_rollout`, `_audit_valid`.
- **Deterministic adapters:** `FakeGateway` (healthy in-memory cluster), `SlowGateway` (patch
  exceeds timeout), `UnavailablePatchGateway`, **`OutageGateway`** (serves reads until
  `outage=True`, then all seven gateway methods raise — used so evidence collection succeeds before
  a simulated API outage at remediation time), `CaptureGateway`.
- **13 scenarios** (`SCENARIOS` tuple): `happy_path_kind_recovery` (real kind cluster,
  `agentic-sre-demo/web`), `ollama_unavailable`, `invalid_investigation_output` (invalid JSON +
  invalid schema), `invalid_evidence_reference`, `policy_denial`, `rejected_approval`,
  `expired_approval`, `modified_remediation_plan`, `duplicate_execution`,
  `kubernetes_api_unavailable`, `execution_timeout`, `failed_recovery_verification`
  (real `crash-demo` workload), `verification_failed_unavailable`.
- **Auth:** uses the documented local-only dev tokens (`local-dev-operator-token`,
  `local-dev-approver-token`, `local-dev-admin-token`).
- **Run:** `bash scripts/run_kind_demo.sh` (which ends with
  `AGENTIC_SRE_DEMO_CONTEXT=kind-agentic-sre .venv/bin/python demonstration.py`), or directly
  `.venv/bin/python demonstration.py` after the demo cluster/workloads are deployed. Exit code 0
  only when all scenarios pass; results persist to `docs/demo-results.json`.

## `scripts/`, `jenkins/`, `dashboard/`, `demo-data/`

- `scripts/run_kind_demo.sh` — creates/uses the isolated kind cluster `agentic-sre` (context
  `kind-agentic-sre`; never `ai-autonomy-demo`), loads `nginxinc/nginx-unprivileged:1.27-alpine`,
  `busybox:1.36` and `agentic-sre-api:local`, applies namespace/RBAC/workload/api manifests, waits
  for rollouts, probes in-cluster `/health/ready`, then runs `demonstration.py` from `.venv`.
- `scripts/validate_jenkinsfile.py` — stdlib-only static validation: required stages/snippets,
  balanced delimiters, no tab indentation, no destructive commands (`kubectl delete cluster`,
  `rm -rf /`, `terraform destroy`), no `|| true` masking, blocking trivy exit codes (also checks
  `jenkins/shared-library/vars/buildAndScanImage.groovy`). Default target `Jenkinsfile`; exits 1
  with `ERROR:` lines on failure (expected success message per `main()`:
  `Jenkinsfile validation passed: Jenkinsfile`).
- `jenkins/shared-library/vars/` — `runPythonQualityChecks.groovy`, `buildAndScanImage.groovy`
  invoked by `Jenkinsfile` via `@Library('agentic-sre-shared-library@main')`. Stages: Checkout,
  Install dependencies, Lint and format, Type check, Unit and API tests, Database integration tests,
  SAST (semgrep), Secret scan (gitleaks), Dependency scan, Build container image, Container scan
  (trivy), Manifest validation, Kind integration (optional, parameter `RUN_KIND_INTEGRATION`).
  **No Jenkins controller exists locally — the pipeline is statically validated only**
  (`README.md`, `docs/DEPLOYMENT.md`).
- `dashboard/index.html` — mirror of the embedded dashboard shell.
- `demo-data/*.db` — 14 SQLite files (one per scenario variant; `-wal`/`-shm` files are cleaned per
  run) produced by the demo scenarios; safe to delete, they are regenerated by `demonstration.py`.

## Test inventory

Counts are **collected test-case counts** per file (parametrized cases included), as recorded in
[`COMPLETION_AUDIT_REPORT.md`](COMPLETION_AUDIT_REPORT.md) line-by-line and matching
[`TEST_RESULTS.md`](TEST_RESULTS.md); total **259** at **92.69% coverage** (gate ≥90%). Test
*functions* are fewer in parametrized files. `tests/conftest.py` supplies shared fixtures
(`FakeGateway`, `client`, `workflow_app`/`workflow_client`, role header fixtures, `log_sink`, and an
autouse fixture that strips `AGENTIC_SRE_*` from the environment).

| Test file | Covers | Cases |
|---|---|---|
| `tests/policy/test_policy.py` | 7 scenario outcomes, 8 preconditions (each deny path), LLM-independence of policy, parameter bounds/validation, plan build/hash/verify, evidence hash sensitivity, DNS/naive-datetime edges | 55 |
| `tests/execution/test_executor.py` | All four typed handlers, rollback revision selection, scope validation, UID drift (incl. missing UID), retry/timeout classification, gateway error mapping, lazy gateway | 27 |
| `tests/api/test_workflow_api.py` | Full lifecycle persistence, dashboard/metrics reflection, alert idempotency/validation, policy denies, self-approval, approval states, plan tampering (execution + decision), duplicate execution, execution failure surfacing, recovery outcomes, audit tamper over API, redaction, injection flag, stale `resolved_at`, execution-id requirement | 26 |
| `tests/unit/test_llm.py` | Prompt delimiters/neutralization, baseline text, FakeProvider modes, all fallback error types, injection flagging/handling, citation-subset rejection, Ollama HTTP success/retry/4xx/timeout/connection/malformed/non-text (mocked), `build_provider` selection | 22 |
| `tests/api/test_auth.py` | 401/WWW-Authenticate paths, four-role matrix (read vs operate vs approve), explicit env tokens, production 503-with-health, correlation-ID echo/generation, dev-token non-loopback opt-in, metrics route templates | 22 |
| `tests/unit/test_security.py` | `Identity.has_role`, dev-token load rules, production refusal, explicit token parsing, invalid auth config, injection pattern detection, benign text, neutralization truncation/multiple occurrences | 20 |
| `tests/recovery/test_recovery.py` | All four overall outcomes, per-check rules (rollout, readiness, resource health, service, PVC), applicability exclusion, empty-selector safety, `to_dict` shapes | 20 |
| `tests/integration/test_manifests.py` | Namespaces/services/workloads, namespace-scoped least-privilege RBAC, binding subjects, security contexts, API manifest persistence/probes/SA, synthetic demo workloads, Compose postgres/redis/api wiring, Dockerfile non-root, absence of destructive/host-access fields | 9 |
| `tests/unit/test_config.py` | Local-safe defaults, `AGENTIC_SRE_` prefix, production docs disabled, invalid port/environment/log level | 8 |
| `tests/unit/test_redaction.py` | Sensitive keys, bearer/credential-prefix masking, recursive structures, quoted JSON/camelCase/compound keys, plain-text preservation | 19 |
| `tests/api/test_health.py` | `/health`, `/health/live`, `/health/ready` application check, docs outside production, `/redoc` never registered, docs disabled in production | 6 |
| `tests/unit/test_audit.py` | Chain append+verify, modified event detection, deleted-event detection, empty chain, deterministic field-covering hash | 5 |
| `tests/unit/test_metrics.py` | Counter/gauge/summary rendering, queryable values + reset, singleton registry, label escaping | 4 |
| `tests/security/test_request_context.py` | Valid ID echo, untrusted ID replacement, absent ID generation, unhandled exception hygiene | 4 |
| `tests/integration/test_migrations.py` | SQLite upgrade/status/downgrade, migration ping, `Database.ping` failure path, PostgreSQL migrations + append-only trigger (env-gated) | 4 |
| `tests/e2e/test_kind_e2e.py` | Real-cluster isolation (`kind-agentic-sre` ≠ `kind-ai-autonomy-demo`) + workloads exist, full recovery workflow against kind, `crash-demo` never marked recovered (skip-gated by `AGENTIC_SRE_RUN_KIND_E2E=1`) | 3 |
| `tests/api/test_regressions.py` | Concurrent execution consumes a single-use approval exactly once, second approval for the same plan blocked, evidence collection skips out-of-allowlist namespaces | 3 |
| `tests/unit/test_logging.py` | JSON and console log formats | 2 |
| **Total** | | **259** |

## How to run

All commands below are copied from `Makefile`, `pyproject.toml`, `README.md` or the scripts
themselves. Outputs are **expected behavior** derived from those files, not captured session output.

### Quality gates (local)

```bash
# One-time setup (README "Local setup")
poetry check --lock
poetry env use python3.14
poetry install

# Individual gates (Makefile)
make lint        # poetry run ruff check . && poetry run ruff format --check .
make typecheck   # poetry run mypy src   (strict mode per pyproject [tool.mypy])
make test        # poetry run pytest
make check       # lint + typecheck + test
```

`pytest` runs with the addopts from `pyproject.toml`:
`-ra --strict-markers --strict-config --cov=agentic_sre --cov-report=term-missing --cov-fail-under=90`
— i.e. coverage below 90% fails the run. Expected: the suite passes with ≥90% coverage (the
completion audit recorded 259 passed / 92.69%). Formatting/lint conventions: ruff line length 100,
selected rule families `E,F,I,B,UP,ASYNC,C4,SIM,S,RUF,PT` with `S101` ignored under `tests/**`.

Run the API locally (Makefile `run`):

```bash
poetry run python -m agentic_sre.api.main
# expected: listens on http://127.0.0.1:8000 (AGENTIC_SRE_API_HOST/PORT defaults)
```

### Docker Compose

```bash
docker compose config --quiet
docker compose up --build -d
docker compose ps
curl -sS http://127.0.0.1:8000/health/ready
docker compose down
```

Expected: `postgres` and `redis` become healthy, the `api` container runs
`python -m agentic_sre.persistence.migrate upgrade` before `python -m agentic_sre.api.main`;
`/health/ready` reports `application`, `database` and `redis` checks (`ok` ⇒ HTTP 200).

### kind demo (real cluster, 13 scenarios)

```bash
bash scripts/run_kind_demo.sh
```

Expected: creates/uses cluster `agentic-sre` (context `kind-agentic-sre`), deploys RBAC + synthetic
workloads + the API, then runs `demonstration.py`; on success all 13 scenarios print `PASS` and
`docs/demo-results.json` is rewritten with `"passed": 13`.

### Full test run including kind E2E and PostgreSQL

```bash
AGENTIC_SRE_RUN_KIND_E2E=1 \
AGENTIC_SRE_TEST_POSTGRES_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre_test" \
.venv/bin/python -m pytest -q
```

Both gates are skip-gated otherwise: `tests/e2e/test_kind_e2e.py` skips without
`AGENTIC_SRE_RUN_KIND_E2E=1`; `tests/integration/test_migrations.py::test_postgres_migrations_and_append_only_audit_trigger`
skips without `AGENTIC_SRE_TEST_POSTGRES_URL`. The Postgres URL above matches the Compose
credentials/ports in `docker-compose.yml` (local dev only).

### Database migrations

```bash
poetry run python -m agentic_sre.persistence.migrate upgrade   # apply pending versions
poetry run python -m agentic_sre.persistence.migrate status    # applied/pending lists
poetry run python -m agentic_sre.persistence.migrate downgrade  # local/test only: drops schema
```

### Jenkinsfile static validation

```bash
python3 scripts/validate_jenkinsfile.py
# expected: "Jenkinsfile validation passed: Jenkinsfile" and exit 0 (no Jenkins required)
```

### CI stages (for reference)

`Jenkinsfile` runs: Checkout → Install dependencies → Lint and format → Type check → Unit and API
tests → Database integration tests → SAST (semgrep) → Secret scan (gitleaks) → Dependency scan →
Build container image → Container scan (trivy) → Manifest validation → Kind integration (optional,
`RUN_KIND_INTEGRATION` parameter). Execution on a real Jenkins controller has **not** been
verified; `scripts/validate_jenkinsfile.py` is the local substitute.

## Related documents

- [Architecture deep dive](ARCHITECTURE_DEEP_DIVE.md) — data flow, schema, policy/executor/audit detail
- [Architecture (status and target state)](ARCHITECTURE.md)
- [API reference](API_REFERENCE.md) · [Operator runbook](OPERATOR_RUNBOOK.md) · [Troubleshooting](TROUBLESHOOTING.md)
- [Security and governance guide](SECURITY_AND_GOVERNANCE_GUIDE.md) · [Security model](SECURITY_MODEL.md)
- [Agent workflow and OpenCode roles](AGENT_WORKFLOW.md)
- [Test results](TEST_RESULTS.md) · [Completion audit report](COMPLETION_AUDIT_REPORT.md)
- [Deployment](DEPLOYMENT.md) · [Demonstration and E2E](DEMO_AND_E2E.md)
