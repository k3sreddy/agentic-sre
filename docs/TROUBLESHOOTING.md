# Troubleshooting — Agentic SRE (local/disposable environment)

Symptom → diagnostic → root cause → fix for the failures most likely during local
operation. Every command here is taken from repository files (`Makefile`, `pyproject.toml`,
`docker-compose.yml`, `scripts/`, `README.md`) or from the verified live walkthrough
executed **2026-12-28**; outputs are labelled **observed** (captured live) or
**expected** (what the command should produce).

**Companion documents:** [`OPERATOR_RUNBOOK.md`](OPERATOR_RUNBOOK.md),
[`API_REFERENCE.md`](API_REFERENCE.md), [`DEMO_WALKTHROUGH.md`](DEMO_WALKTHROUGH.md),
[`STAFF_ENGINEER_DEMO_SCRIPT.md`](STAFF_ENGINEER_DEMO_SCRIPT.md),
[`ARCHITECTURE_DEEP_DIVE.md`](ARCHITECTURE_DEEP_DIVE.md), [`CODEBASE_GUIDE.md`](CODEBASE_GUIDE.md),
[`SECURITY_AND_GOVERNANCE_GUIDE.md`](SECURITY_AND_GOVERNANCE_GUIDE.md),
[`DEPLOYMENT.md`](DEPLOYMENT.md), [`TEST_RESULTS.md`](TEST_RESULTS.md),
[`DECISIONS.md`](DECISIONS.md).

**Safety reminders:** never `docker compose down -v`; never touch the kind cluster
`ai-autonomy-demo`; no production access; never read `.env`.

---

## Quick index

| # | Symptom | Section |
|---|---|---|
| 1 | 422 `validation_error` with `literal_error` on approval decision | §1 |
| 2 | 404 `not_found` posting an approval decision with a numeric id | §2 |
| 3 | 422 on `POST /api/v1/executions` (missing field) | §3 |
| 4 | 422 on `POST …/verify-recovery` | §4 |
| 5 | 404 calling the policy endpoint at `/policy` | §5 |
| 6 | 401 without token / 403 viewer on privileged POST | §6 |
| 7 | Compose service unhealthy | §7 |
| 8 | Migration failures / non-empty `pending` | §8 |
| 9 | `kubectl` acting on the wrong cluster/context | §9 |
| 10 | Ollama connection refused during investigations | §10 |
| 11 | Coverage gate failure (`--cov-fail-under=90`) | §11 |
| 12 | ruff / mypy failures | §12 |
| 13 | Demo scenario failure (incl. crash-demo pre-crash window race, fixed 2026-12-28) | §13 |
| 14 | PostgreSQL connection refused on 127.0.0.1:55432 | §14 |
| 15 | `GET /api/v1/audit/verify` reports `valid: false` | §15 |
| 16 | `crash-demo` pod in CrashLoopBackOff | §16 |
| 17 | API will not start / 503 on protected endpoints | §17 |
| 18 | `POST /plans/{id}/approval-requests` returns 409 | §18 |
| 19 | Ollama profile investigation times out or is very slow (CPU-only) | §19 |
| 20 | `helm install`/server dry-run rejects existing namespaces | §20 |
| 21 | Local Jenkins sandbox build failures (checkout, Python import, path) | §21 |
| 22 | Prometheus target `down` or Grafana dashboard has no data (incl. exporter/rule/node-exporter issues) | §22 |

---

## §1 — Approval decision rejected: `literal_error`

- **Symptom:** `POST /api/v1/approvals/{approval_id}/decision` with
  `{"decision": "approved"}` (or `"rejected"`) returns **422**:

```json
{"error":{"code":"validation_error","message":"request validation failed",
 "details":[{"location":["body","decision"],
 "message":"Input should be 'approve' or 'reject'","type":"literal_error"}],
 "request_id":"…"}}
```

- **Diagnostic command (expected):**

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/approvals/apr-XXXX/decision \
  -H 'Authorization: Bearer local-dev-approver-token' \
  -H 'Content-Type: application/json' \
  -d '{"decision":"approved"}'
```

- **Root cause:** `ApprovalDecisionCreate.decision` is a Pydantic
  `Literal["approve", "reject"]` (`src/agentic_sre/api/schemas/workflow.py`); the
  `approved`/`rejected` words are the *result statuses*, not accepted *decision verbs*.
  Observed as `literal_error` detail in the live walkthrough (2026-12-28).
- **Fix:** send `{"decision":"approve"}` or `{"decision":"reject"}` (observed correct form
  in `tests/api/test_workflow_api.py::approve_plan`).
- **Prevention:** see the validation-rule index in [`API_REFERENCE.md`](API_REFERENCE.md) §7.

## §2 — Approval decision 404 with a numeric id

- **Symptom:** `POST /api/v1/approvals/1/decision` (or `GET /api/v1/approvals/1`) returns
  **404** `{"error":{"code":"not_found","message":"approval 1 was not found",…}}`
  (observed 2026-12-28: numeric → `not_found`).
- **Diagnostic:** list approvals to get the real identifier:

```bash
curl -sS -H 'Authorization: Bearer local-dev-viewer-token' \
  http://127.0.0.1:8000/api/v1/approvals
```

- **Root cause:** `{approval_id}` path parameters are string UIDs of the form
  `apr-<12 hex>` (generated in `RemediationService.request_approval`), not numeric primary
  keys. The DB row `id` is only exposed inside the JSON body, never as a path parameter.
- **Fix:** use the `approval_id` field (`apr-…`) from the create/list response. The same
  rule applies to `plan_id` (`plan-…`), `execution_id` (`exec-…`), `verification_id`
  (`ver-…`); incident sub-resources use the **numeric** `incident_id` instead
  (see [`API_REFERENCE.md`](API_REFERENCE.md) §7).

## §3 — `POST /api/v1/executions` returns 422

- **Symptom:** 422 `validation_error` with `details[].type = "missing"` when `plan_id`
  and/or `approval_id` is omitted (both required — observed 2026-12-28).
- **Diagnostic (expected):**

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/executions \
  -H 'Authorization: Bearer local-dev-operator-token' \
  -H 'Content-Type: application/json' -d '{"plan_id":"plan-…"}'
```

- **Root cause:** `ExecutionCreate` defines `plan_id` and `approval_id` as required
  strings (3–96 chars); an execution is only meaningful as a hash-bound pair of plan +
  approval.
- **Fix:** send both: `{"plan_id":"plan-…","approval_id":"apr-…","idempotency_key":"…"}`.
  Also verify the approval is `approved`, unconsumed and unexpired — otherwise you get
  **403** `approval_not_approved` or **409** `approval_already_used`/`approval_expired`
  (see [`API_REFERENCE.md`](API_REFERENCE.md) §5.6).

## §4 — `POST …/verify-recovery` returns 422

- **Symptom:** 422 `validation_error`, message `execution_id is required for recovery
  verification` when `execution_id` is omitted; 422 `missing` when `plan_id` is omitted.
  Both are required in practice (observed 2026-12-28).
- **Diagnostic (expected):**

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/incidents/1/verify-recovery \
  -H 'Authorization: Bearer local-dev-operator-token' \
  -H 'Content-Type: application/json' -d '{"plan_id":"plan-…"}'
```

- **Root cause:** `RecoveryVerificationCreate` marks `plan_id` required and
  `execution_id` optional at the schema level, but `RemediationService.verify_recovery`
  explicitly rejects `execution_id=None` with a `ValidationError` (422) because
  verification must be linked to a concrete execution. Mismatched pairs produce **404**
  (plan not in incident, or execution not in plan).
- **Fix:** send `{"plan_id":"plan-…","execution_id":"exec-…"}` — exactly what
  `demonstration.py` and `tests/api/test_workflow_api.py` do.

## §5 — Policy evaluation 404 at `/policy`

- **Symptom:** `POST /api/v1/incidents/1/policy` (or `/evaluate_policy`) → **404**
  `not_found` (observed 2026-12-28 for a wrong path).
- **Diagnostic (expected):**

```bash
curl -sS -o /dev/null -w '%{http_code}\n' -X POST \
  http://127.0.0.1:8000/api/v1/incidents/1/evaluate-policy \
  -H 'Authorization: Bearer local-dev-operator-token'
```

- **Root cause:** the route is registered as
  `POST /api/v1/incidents/{incident_id}/evaluate-policy` (hyphenated, in
  `src/agentic_sre/api/routes/workflow.py`).
- **Fix:** use `/evaluate-policy`. Other sub-resource verbs to copy exactly:
  `/evidence`, `/investigate`, `/policy-decisions`, `/verify-recovery`,
  `/approval-requests`, `/decision`.

## §6 — 401 without token / 403 for viewer

- **Symptom A:** any `/api/v1/**` or `/metrics` request without
  `Authorization: Bearer …` → **401**
  `{"error":{"code":"unauthorized","message":"missing bearer token",…}}` with
  `WWW-Authenticate: Bearer` (observed 2026-12-28).
- **Symptom B:** viewer token on a privileged POST (ingest/investigate/execute/decide) →
  **403** `{"error":{"code":"forbidden","message":"role required: one of operator, admin",…}}`
  (observed 2026-12-28 for viewer on privileged POST).
- **Diagnostic (expected):**

```bash
curl -sS http://127.0.0.1:8000/api/v1/incidents            # no token → expect 401
curl -sS -H 'Authorization: Bearer local-dev-viewer-token' \
  -X POST http://127.0.0.1:8000/api/v1/alerts \
  -H 'Content-Type: application/json' -d '{"summary":"x"}'   # viewer → expect 403
```

- **Root cause:** `get_current_identity`/`require_roles` in `src/agentic_sre/api/auth.py`;
  role sets are defined per route group (`READ_ROLES`, `OPERATE_ROLES`, `APPROVE_ROLES`).
  A wrong token value yields 401 `invalid bearer token`; a valid token without the needed
  role yields 403.
- **Fix:** attach the correct local dev token for the role
  (table in [`API_REFERENCE.md`](API_REFERENCE.md) §2.1). If **every** protected endpoint
  returns **503** `authentication is not configured`, see §17.

## §7 — Compose service unhealthy

- **Symptom:** `docker compose ps` shows `postgres`, `redis` or `api` as `unhealthy`,
  restarting or exited; API not answering on 127.0.0.1:8000.
- **Diagnostic commands:**

```bash
docker compose ps                       # expected: all three services healthy
docker compose logs --tail=100 api      # API startup/migration errors
docker compose logs --tail=100 postgres # DB init errors
docker compose exec -T postgres pg_isready -U agentic_sre   # see §14
```

- **Root cause (typical):** API starts before dependencies are ready (compose prevents this
  via `depends_on: condition: service_healthy`, so an unhealthy dependency usually means the
  dependency itself failed), a host port conflict on 55432/56379/8000, Docker daemon not
  running, or a migration error in the API container command
  (`migrate upgrade && api.main`).
- **Fix:** `docker compose up -d` (idempotent recreate, never `-v`); free the conflicting
  port or override `AGENTIC_SRE_PG_PORT`/`AGENTIC_SRE_REDIS_PORT`/`AGENTIC_SRE_HOST_PORT`
  in local `.env` (documented in `.env.example`); check §8 for migration errors.
- **Observed healthy baseline (2026-12-28):** api/postgres/redis all healthy; ports
  loopback-only (`127.0.0.1:8000`, `127.0.0.1:55432`, `127.0.0.1:56379`).

## §8 — Migration failures / pending migrations

- **Symptom:** API logs show `migrate upgrade` errors, or `migrate status` shows a
  non-empty `pending` list; feature requests fail with database errors (missing table).
- **Diagnostic (observed healthy baseline, 2026-12-28):**

```bash
docker compose exec -T api python -m agentic_sre.persistence.migrate status
# applied: ['0001_initial', '0002_audit_append_only']
# pending: []
```

- **Root cause:** migrations are recorded in an `applied` table inside the target DB;
  failures come from a stale/locked database, an interrupted first boot, or running the
  status/upgrade command against a different database than the API uses (e.g. the
  `agentic_sre_test` DB used only by tests).
- **Fix:**

```bash
docker compose exec -T api python -m agentic_sre.persistence.migrate upgrade
# expected when current: applied: none (up to date)
```

  Then restart the API (`docker compose up -d`) and re-check `/health/ready`.
  **Never** drop tables or delete the `pgdata` volume to "fix" migrations — that destroys
  the hash-chained audit trail. The migration/trigger tests live in
  `tests/integration/test_migrations.py`.

## §9 — Wrong kind cluster/context

- **Symptom:** `kubectl` errors about missing namespaces/deployments
  (`agentic-sre-demo`, `agentic-sre-system`) or, worse, commands appear to target the
  unrelated `ai-autonomy-demo` cluster.
- **Diagnostic commands (expected; observed cluster state 2026-12-28):**

```bash
kind get clusters                 # observed: includes agentic-sre AND ai-autonomy-demo
kubectl config current-context    # observed: kind-agentic-sre
kubectl --context kind-agentic-sre get namespaces
# observed: agentic-sre-demo, agentic-sre-system (+ cluster system namespaces)
```

- **Root cause:** the host kubeconfig default context points at another cluster (e.g.
  `ai-autonomy-demo`), or `AGENTIC_SRE_DEMO_CONTEXT` was overridden.
- **Fix:** always pass `--context kind-agentic-sre` explicitly, or export
  `AGENTIC_SRE_DEMO_CONTEXT=kind-agentic-sre` — this is exactly what
  `scripts/run_kind_demo.sh` does (`kubectl --context "${CONTEXT}" …`). **Never** delete,
  drain or mutate `ai-autonomy-demo`; recovery for this stack never requires touching it.

## §10 — Ollama connection refused during investigations (EXPECTED when profile is not running)

- **Symptom:** `POST …/investigate` succeeds (201) but the investigation has
  `success: false`, `error_type: "provider_unavailable"` (or similar), `provider` recorded,
  `hypothesis` equal to the deterministic `baseline_hypothesis`, low/zero confidence.
  API logs may show connection-refused errors to `http://127.0.0.1:11434` (host) or
  `http://ollama:11434` (Compose API when the `ollama` profile is not started).
- **Diagnostic (expected):**

```bash
curl -sS http://127.0.0.1:11434/api/tags   # refused when the optional profile is not running
docker compose --profile ollama ps          # shows the ollama service only when started
```

- **Root cause:** the optional `ollama` Compose profile (`docker compose --profile ollama up -d
  ollama`, `127.0.0.1:11434`) is not running. There is still no host Ollama binary in this
  environment. `AGENTIC_SRE_LLM_PROVIDER` defaults to `ollama`; on provider failure the
  investigation layer falls back to a deterministic baseline so policy evaluation stays safe
  (by design: LLM output never authorizes remediation). **(observed 2026-12-29)** with the
  profile running and `llama3.2:1b` pulled, live investigations returned `success: true`,
  `provider: "ollama"`, confidence `0.9` and valid citations (87.36 s host / 49.30 s Compose).
- **Fix:** none required for fallback — it is expected and covered by tests
  (`tests/unit/test_llm.py`) and the demo's negative scenarios. To exercise the live local
  success path, start the profile and pull the model:

```bash
docker compose --profile ollama up -d ollama
docker compose exec ollama ollama pull llama3.2:1b
```

  To keep deterministic offline behavior instead, set `AGENTIC_SRE_LLM_PROVIDER=fake` (or
  `none`) in local `.env` (documented in `.env.example`). Treat an investigation as failed only
  if even the deterministic baseline is missing.

## §11 — Coverage gate failure

- **Symptom:** `make test` / `pytest` exits non-zero with
  `FAIL Required test coverage of 90% not reached` (threshold from
  `pyproject.toml`: `--cov-fail-under=90`) or with actual test failures.
- **Diagnostic commands:**

```bash
make test                      # pytest with --cov=agentic_sre --cov-report=term-missing
.venv/bin/python -m pytest -q   # same gate; shows missing lines per module
```

- **Root cause:** new code not covered by tests, deleted tests, or collection errors; the
  gate is intentionally strict (observed passing baseline 2026-12-28:
  **259 passed, coverage 92.69%** with the kind-E2E/PostgreSQL env documented in
  [`OPERATOR_RUNBOOK.md`](OPERATOR_RUNBOOK.md) Procedure 11).
- **Fix:** add/extend tests for the uncovered lines (see `--cov-report=term-missing`
  output), then re-run `make check`. Do not lower `--cov-fail-under` to mask a gap — the
  threshold is a project quality gate; changing it is a human decision.

## §12 — ruff / mypy failures

- **Symptom:** `make lint` or `make typecheck` exits non-zero.
- **Diagnostic commands (from `Makefile`):**

```bash
make lint        # ruff check . && ruff format --check .
make typecheck   # mypy src   (strict mode, pydantic plugin)
make format      # ruff format . && ruff check --fix .  (safe autofixes)
```

- **Root cause:** formatting drift, lint rule violations (ruff selects E,F,I,B,UP,ASYNC,C4,SIM,S,RUF,PT;
  line length 100, target py312) or strict-typing errors (mypy `strict = true`,
  `warn_unreachable`, pydantic mypy plugin).
- **Fix:** run `make format` first, re-run `make lint`; fix remaining mypy errors manually
  (do not blanket-ignore; `kubernetes.*` stubs are already the only configured override).
  Full gate: `make check`.

## §13 — Demo scenario failures

- **Symptom:** `bash scripts/run_kind_demo.sh` exits non-zero, or
  `.venv/bin/python demonstration.py` raises `DemoAssertionError` with a scenario label;
  `docs/demo-results.json` shows failed scenarios. Passing baseline (observed 2026-12-28):
  **13/13 persisted**.
- **Diagnostic commands:**

```bash
kubectl --context kind-agentic-sre -n agentic-sre-demo get pods
kubectl --context kind-agentic-sre -n agentic-sre-system get pods
kubectl --context kind-agentic-sre -n agentic-sre-demo logs deploy/crash-demo --tail=50
cat docs/demo-results.json    # per-scenario results and error text
```

- **Root causes and fixes:**

  1. **Pre-crash window race (FIXED 2026-12-28).** After the restart remediation on
     `crash-demo`, the fresh pod briefly reports `Running`/`Ready` *before* its container
     executes `exit 1`. A verifier read during that window legitimately saw "recovered" and
     the scenario failed. **Fix (implemented in `demonstration.py`):** instead of a fixed
     sleep, the demo polls (20s deadline) for an actual failure signal — first container
     restart, lost `Ready` condition, `Failed`/`Pending`/`Unknown` phase, or no active pod —
     and only then calls `verify-recovery`. If you see
     `crash-demo failure (restart/lost readiness) not observed within 20s`, the workload
     never became unhealthy: check the pod logs and manifest
     (`infrastructure/kubernetes/demo/workloads.yaml`, container command
     `sh -c "echo synthetic crashloop; exit 1"`).
  2. **Demo run before workloads/API deployed:** error mentions
     `crash-demo workload is not deployed; run scripts/run_kind_demo.sh first`.
     **Fix:** run the full script — it is idempotent (creates cluster if missing, loads
     images, applies manifests, restarts and waits for the API deployment, checks
     in-cluster readiness).
  3. **Stale API image in kind:** the script deliberately `rollout restart`s
     `deployment/agentic-sre-api` so freshly loaded images/ConfigMap edits take effect;
     if you bypass the script, do the same two `kubectl rollout restart/status` commands
     (see [`OPERATOR_RUNBOOK.md`](OPERATOR_RUNBOOK.md) Procedure 13).
  4. **Wrong context** → §9.
- **Reference:** `scripts/run_kind_demo.sh`, `demonstration.py`, `tests/e2e/test_kind_e2e.py`
  (gated by `AGENTIC_SRE_RUN_KIND_E2E=1`), [`DEMO_AND_E2E.md`](DEMO_AND_E2E.md),
  [`DEMO_WALKTHROUGH.md`](DEMO_WALKTHROUGH.md).

## §14 — PostgreSQL connection refused (127.0.0.1:55432)

- **Symptom:** `psycopg`/`curl`/tests fail with `Connection refused` on
  `127.0.0.1:55432`; the full test suite with `AGENTIC_SRE_TEST_POSTGRES_URL=…:55432/…`
  cannot connect; `/health/ready` reports `database: unavailable`.
- **Diagnostic (observed healthy output, 2026-12-28):**

```bash
docker compose ps
docker compose exec -T postgres pg_isready -U agentic_sre
# observed: /run/postgresql:5432 - accepting connections
```

- **Root cause:** the Postgres container is not running (stack not started or crashed), a
  different service occupies host port 55432, or `AGENTIC_SRE_PG_PORT` was overridden in
  `.env` so the expected port moved.
- **Fix:** `docker compose up -d` (starts postgres, waits for its healthcheck, then the
  API); free the conflicting port or align the port override; verify with the command above
  and then `curl -sS http://127.0.0.1:8000/health/ready` (expect
  `"database":"ok"`). **Never** remove the `pgdata` volume.

## §15 — Audit chain reports invalid

- **Symptom:** `GET /api/v1/audit/verify` returns
  `{"valid": false, "event_count": N, "first_invalid_id": X, "reason": "…"}`; dashboard
  `audit_chain.valid` is `false`.
- **Diagnostic (expected):**

```bash
curl -sS -H 'Authorization: Bearer local-dev-viewer-token' \
  http://127.0.0.1:8000/api/v1/audit/verify
```

- **Root cause:** each event stores `prev_hash`/`event_hash` (SHA-256 chain); `valid: false`
  means a row was modified/inserted out of band, or rows predate the chain, or (known
  limitation **L-4**) an append-only guarantee is unavailable — the PostgreSQL append-only
  trigger ships in migration `0002_audit_append_only`, while **SQLite-in-kind runs cannot
  guarantee append-only audit** (recorded in [`DECISIONS.md`](DECISIONS.md) D-2026-12-28-d
  and [`SECURITY_MODEL.md`](SECURITY_MODEL.md)).
- **Fix:** on Compose/PostgreSQL, ensure migration `0002` is applied (§8) and stop any
  direct DB writes; investigate `first_invalid_id` via `GET /api/v1/audit?limit=…`.
  If the environment is the disposable kind/SQLite demo, treat the limitation as known and
  prefer the PostgreSQL-backed checks (`tests/integration/test_migrations.py`,
  `tests/unit/test_audit.py`). Never "fix" by deleting audit rows.

## §16 — `crash-demo` pod in CrashLoopBackOff (INTENTIONAL)

- **Symptom:** `kubectl --context kind-agentic-sre -n agentic-sre-demo get pods` shows
  `crash-demo-… 0/1  CrashLoopBackOff` (or `Error`/`Running` flapping).
- **Diagnostic:**

```bash
kubectl --context kind-agentic-sre -n agentic-sre-demo describe pod -l app=crash-demo
kubectl --context kind-agentic-sre -n agentic-sre-demo logs -l app=crash-demo --tail=20
# expected log line: synthetic crashloop
```

- **Root cause:** **this is the deliberate synthetic failure workload.** The container
  command in `infrastructure/kubernetes/demo/workloads.yaml` is
  `sh -c "echo synthetic crashloop; exit 1"` — it exits immediately on purpose so the demo
  has a persistently unhealthy target for CrashLoopBackOff investigation and
  rollback/scale remediation scenarios.
- **Fix:** none — do not "repair" `crash-demo`; the demo and several test scenarios depend
  on it being unhealthy. The healthy counterpart workload is `web` (nginx-unprivileged with
  a readiness probe). Only investigate if the workload is *missing* entirely (§13.2).

## §17 — API will not start / 503 on protected endpoints

- **Symptom A:** process exits with an auth configuration error, or protected endpoints all
  return **503** `{"error":{"code":"service_unavailable","message":"authentication is not
  configured",…}}` while `/health/live` stays 200.
- **Symptom B:** `Address already in use` on start.
- **Diagnostic:**

```bash
make run                       # or: .venv/bin/python -m agentic_sre.api.main
curl -sS http://127.0.0.1:8000/health/live
```

- **Root cause A:** invalid `AGENTIC_SRE_AUTH_TOKENS` JSON (must map token →
  `{"username": …, "roles": [one of viewer|operator|approver|admin]}`), or built-in dev
  tokens requested on a non-loopback bind without the explicit
  `AGENTIC_SRE_ALLOW_DEV_TOKENS_ON_NON_LOOPBACK=true` opt-in (enforced in
  `src/agentic_sre/api/app.py`; Compose sets the opt-in because it binds `0.0.0.0`
  in-container with a loopback host port).
- **Root cause B:** another process (a previous API instance or Compose stack) already owns
  port 8000.
- **Fix A:** correct the JSON or remove `AGENTIC_SRE_AUTH_TOKENS` to use the four local dev
  tokens (dev-only; production requires explicit tokens — see
  [`SECURITY_AND_GOVERNANCE_GUIDE.md`](SECURITY_AND_GOVERNANCE_GUIDE.md)).
  **Fix B:** stop the other instance (`make down` or re-run `make run` after freeing the
  port); health endpoints remain up in both cases by design.

## §18 — `POST /plans/{plan_id}/approval-requests` returns 409

- **Symptom:** 409 with one of: `invalid_plan_state`, `plan_expired`, `plan_tampered`.
- **Diagnostic (expected):**

```bash
curl -sS -H 'Authorization: Bearer local-dev-viewer-token' \
  http://127.0.0.1:8000/api/v1/plans/plan-…     # inspect status/expires_at/plan_hash
```

- **Root cause:** `invalid_plan_state` — the plan is not in `proposed`/`approval_rejected`
  (e.g. already `awaiting_approval`, `approved`, `executed`; a second concurrent request is
  refused by design — see `tests/api/test_regressions.py`); `plan_expired` — past
  `expires_at` (`AGENTIC_SRE_PLAN_TTL_SECONDS`, default 86400s); `plan_tampered` — stored
  SHA-256 `plan_hash` no longer matches plan content (integrity protection).
- **Fix:** for a fresh decision cycle, evaluate policy again to create a new plan
  (`POST /api/v1/incidents/{id}/evaluate-policy`); never edit stored plans — hash
  re-verification runs again at approval and execution time.

## §19 — Ollama profile investigation times out or is very slow (CPU-only)

- **Symptom:** live `/api/v1/incidents/{id}/investigate` with `provider: "ollama"` takes tens of
  seconds or returns `provider_timeout`/baseline fallback; Ollama logs show high load time.
- **Diagnostic (expected; observed 2026-12-29):**

```bash
docker stats --no-stream agentic-sre-ollama-1   # CPU-quota limited (2.0 CPUs, 4 GB)
docker compose logs --tail 50 ollama
docker compose exec ollama ollama ps            # llama3.2:1b loaded, CPU only (no GPU)
```

- **Root cause:** Docker Desktop on macOS has no GPU passthrough, and Ollama's default thread
  count under the 2-CPU container quota was catastrophically slow (~0.23 tok/s observed);
  initial model load on a memory-pressured host is also slow. The app defaults
  (`llm_timeout_seconds=20`, `llm_max_retries=1`) were tuned for fast/mocked providers.
- **Fix:** the Compose API defaults to `AGENTIC_SRE_OLLAMA_MODEL=llama3.2:1b`,
  `AGENTIC_SRE_OLLAMA_NUM_THREADS=2` (emitted as Ollama `options.num_thread`),
  `AGENTIC_SRE_LLM_TIMEOUT_SECONDS=300` and `AGENTIC_SRE_LLM_MAX_RETRIES=0`. Observed local
  investigations completed in 49–87 s. For faster tests use the `fake` provider; do not raise
  retries for slow CPU inference. `qwen2.5:0.5b` was also pulled but is not the configured model.

## §20 — `helm install`/server dry-run rejects pre-existing namespaces

- **Symptom:** `helm template`/`helm lint` succeed, but `helm install` or `kubectl apply
  --dry-run=server` on rendered output fails with a namespace ownership/label error for
  `agentic-sre-system` or `agentic-sre-demo`.
- **Root cause:** those namespaces were created by `infrastructure/kubernetes/base/namespace.yaml`
  (or the kind demo script), not by the Helm release, so they lack
  `meta.helm.sh/release-name`/`release-namespace` metadata and the
  `app.kubernetes.io/managed-by=Helm` label.
- **Fix:** use `helm template` or `kubectl apply --dry-run=client` for validation on the existing
  cluster, or install into a fresh cluster/namespace. Do not delete the existing namespaces just
  to satisfy Helm ownership locally. `helm lint --strict infrastructure/helm/agentic-sre` (0
  failures) and `make helm-lint` remain the verification gates.

## §21 — Local Jenkins sandbox build failures (checkout, imports, path)

- **Symptom:** build fails in `Checkout` with `file://` blocked, or pytest collection fails with
  `ModuleNotFoundError: No module named 'tests'`, or Jenkinsfile steps cannot see local files.
- **Diagnostic:**

```bash
docker compose --profile jenkins logs --tail 100 jenkins
# authenticated build console:
# curl -sS -u admin:$JENKINS_ADMIN_PASSWORD http://127.0.0.1:8088/job/agentic-sre-pipeline/lastBuild/consoleText
```

- **Root cause and fix (all observed 2026-12-29):**
  - The job checks out `file:///source`; the sandbox sets
    `ALLOW_LOCAL_CHECKOUT=true` in `jenkins/Dockerfile`. A `file://` repo must be a Git
    repository — uncommitted working-tree changes are not in the checkout unless committed or
    mounted as a temporary snapshot repository (as done for the local verification).
  - pytest collection needed the repository root on `sys.path`; `pyproject.toml` now sets
    `pythonpath = ["."]` under `[tool.pytest.ini_options]`.
  - `Jenkinsfile` and the JCasC job intentionally use local-only paths (`/source`); they are not
    intended for a hosted CI system without adaptation.
- **Safety:** the sandbox is loopback-only (`127.0.0.1:8088`), uses the host Docker socket for
  image build/scan, and keeps the default local admin password only for local use.

## §22 — Prometheus target `down` or Grafana dashboard has no data

- **Symptom:** Prometheus `/api/v1/targets` shows a job (e.g. `agentic-sre-api`, `node-exporter`)
  with `health=down` and a `lastError`, or Grafana panels show "No data" even though
  `/api/health` is `ok`.
- **Diagnostic:**

```bash
docker compose --profile monitoring ps
docker compose logs --tail 50 prometheus grafana alertmanager
curl -sS http://127.0.0.1:9090/api/v1/targets | python3 -m json.tool | grep -E 'health|lastError'
curl -sS http://127.0.0.1:9090/api/v1/rules | python3 -m json.tool | grep -E '"name"|"state"'
curl -sS -H "Authorization: Bearer local-dev-viewer-token" http://127.0.0.1:8000/metrics | head
```

- **Root cause and fix (all expected, not failures):**
  - The API is not running → start the stack (`docker compose up -d`) or ensure `api` is healthy;
    Prometheus marks the target `down` until it can scrape, and `AgenticSREApiTargetDown` fires
    after 1 minute (visible in `http://127.0.0.1:9090/alerts` and the Alertmanager UI).
  - Dev tokens disabled or a non-read token in `infrastructure/monitoring/metrics-token` → `/metrics`
    returns 401/403 and the target goes `down`. The mounted token must be a documented local dev
    read token (`local-dev-viewer-token`); never put a production credential there.
  - An exporter container exited (e.g. Postgres/Redis not healthy) →
    `docker compose logs postgres-exporter redis-exporter`; the exporters depend on `postgres`/
    `redis` being healthy, so fix the data store first. `AgenticSREMonitoringTargetDown` and
    `AgenticSRERedisDown` cover these cases.
  - **node-exporter fails with `path / is mounted on / but it is not a shared or slave mount`:**
    Docker Desktop rejects a `/` rootfs bind mount. The Compose file therefore mounts only
    `/proc` and `/sys` read-only; do not re-add `/:/host:ro,rslave` on Docker Desktop. Its
    metrics describe the Linux VM, not macOS.
  - Rules not loaded → `docker compose logs prometheus` shows rule parse errors; validate the
    rule file with
    `docker run --rm -v "$PWD/infrastructure/monitoring/rules.yml:/etc/prometheus/rules.yml:ro"
    --entrypoint promtool prom/prometheus:v2.53.0 check rules /etc/prometheus/rules.yml`.
  - Alertmanager config rejected → `docker compose logs alertmanager`; validate with
    `docker run --rm -v "$PWD/infrastructure/monitoring/alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro"
    --entrypoint amtool prom/alertmanager:v0.27.0 check-config /etc/alertmanager/alertmanager.yml`.
  - Grafana datasource missing → confirm `infrastructure/monitoring/grafana/provisioning/` is
    mounted (it is a read-only bind in `docker-compose.yml`); `GET /api/datasources` should list
    `Prometheus`.
  - Dashboard empty right after startup → the scrape interval is 15 s and panels use `rate(...[5m])`;
    wait a few minutes (or widen the time range) before concluding there is no data.
- **Safety:** the stack is loopback-only with local TSDB; no `remote_write`/`remote_read`, and
  Alertmanager's default `local-null` receiver has no integrations, so no alert notification
  leaves this machine. Never mount a production bearer token or point Prometheus at non-local
  targets for this profile; adding a real notification receiver is a deliberate operator change.

---

## Error envelope reminder

All errors use `{"error": {"code", "message", "request_id"}}` (validation errors add
`details[]`), and every response carries `X-Request-ID`/`X-Correlation-ID` headers — quote
`request_id` when escalating an issue. Full status/code mapping:
[`API_REFERENCE.md`](API_REFERENCE.md) §3–§4.
