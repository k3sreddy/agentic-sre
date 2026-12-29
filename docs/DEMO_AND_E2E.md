# Demonstration and End-to-End Verification

**Last executed:** 2026-12-28
**Persisted results:** `docs/demo-results.json`
**Result:** 13/13 scenarios passed (`summary: {total: 13, passed: 13, failed: 0}`, generated
2026-12-28T03:52:54Z, context `kind-agentic-sre`)

## Public demonstration assets (2026-12-29)

Public-facing LinkedIn assets live in `artifacts/public-demo/v1/`:

| File | Contents |
|---|---|
| `agentic-sre-v1-linkedin-demo.mp4` | 80 s, 1920×1080, 30 fps H.264, no audio — 8 scenes covering detection → incident → evidence → AI → policy → approval → remediation → recovery → audit |
| `agentic-sre-v1-linkedin-hero.png` | Title/message hero embedding a real `/dashboard` screenshot |
| `agentic-sre-v1-incident-workflow.png` | Workflow diagram restricted to implemented stages |
| `agentic-sre-v1-recovery-verification.png` | Frame of the actual `verify-recovery` output |
| `demo-script.md` · `recording-notes.md` | Scene-by-scene script with narration; commands executed, pipeline and limitations |
| `public-disclosure-security-review.md` | Redaction scan results and accepted identifiers |
| `evidence-mapping.md` | Scene → code → captured evidence → test coverage |
| `evidence/` | Redacted verbatim transcripts of every command shown |

The recording was produced from a live 2026-12-29 run (host API on `127.0.0.1:8001` against
`kind-agentic-sre`, Compose stack, Ollama `llama3.2:1b`); the full 13-scenario suite was
re-executed in the same session (`scripts/run_kind_demo.sh`, exit 0, 13/13).


## Running the demonstration

```bash
bash scripts/run_kind_demo.sh
```

The script prepares the isolated kind cluster `agentic-sre` (context `kind-agentic-sre`),
applies the synthetic workloads and in-cluster API, checks in-cluster readiness, and runs
`demonstration.py`. It never targets `ai-autonomy-demo`.

The demonstration executes the real workflow service over real HTTP (FastAPI `TestClient`)
against the real kind cluster for the positive path and the recovery-failure negative path,
with deterministic adapters (`FakeProvider`, injected gateways) for the remaining failure
injections. Results are written to `docs/demo-results.json`.

## Scenarios and observed results

| # | Scenario | Kind | Observed outcome |
|---|---|---|---|
| 1 | `happy_path_kind_recovery` | positive | Alert → evidence → investigation (`fake`) → policy `requires_approval` → plan `restart_deployment` → approval → executor patched Deployment `web` on kind → rollout ready → verification `recovered` (5/5 checks) → incident `resolved`; audit chain valid with 9 events; dashboard totals matched; `execution_id`/`verification_id` persisted. |
| 2 | `ollama_unavailable` | negative | Provider unavailable errors surfaced (`provider_unavailable`); deterministic baseline hypothesis retained; policy still evaluated to `requires_approval` and plan created; audit valid. |
| 3 | `invalid_investigation_output` | negative | Invalid JSON and schema-invalid output rejected as `invalid_output`; safe baseline retained; policy outcome remained `requires_approval`. |
| 4 | `invalid_evidence_reference` | negative | Investigation citing evidence not collected was rejected with `invalid_evidence_reference`; no fabricated citations persisted. |
| 5 | `policy_denial` | negative | `node_not_ready` scenario denied (`deny`); no plan created; incident status `escalated`; audit valid. |
| 6 | `rejected_approval` | negative | Human rejected approval; execution endpoint returned HTTP 403 `approval_not_approved`; zero executions persisted. |
| 7 | `expired_approval` | negative | Expired approval rejected with HTTP 409 `approval_expired`; zero executions persisted. |
| 8 | `modified_remediation_plan` | negative | Tampered plan rejected with HTTP 409 `plan_tampered`; zero executions persisted; audit valid. |
| 9 | `duplicate_execution` | negative | Replay with same approval rejected with `approval_already_used`; reuse of same idempotency key on another plan rejected with `duplicate_execution`; exactly one execution persisted. |
| 10 | `kubernetes_api_unavailable` | negative | Execution failed with `simulated Kubernetes API outage`, one failed attempt persisted, audit valid. |
| 11 | `execution_timeout` | negative | Execution terminated as `timeout` (`execution timeout exceeded`), persisted attempt, audit valid. |
| 12 | `failed_recovery_verification` | negative | Real kind deployment `crash-demo` restarted successfully but remained unhealthy: verification `not_recovered`; checks `deployment_rollout`, `pod_readiness`, `resource_health` failed; incident `not_recovered`. |
| 13 | `verification_failed_unavailable` | negative | Verifier could not reach the cluster: `verification_failed` across checks; incident `verification_failed`. |

## E2E and integration tests

The kind E2E tests are gated so default test runs remain deterministic:

```bash
# Full suite including kind and PostgreSQL integration tests (requires running cluster + Compose)
AGENTIC_SRE_RUN_KIND_E2E=1 \
AGENTIC_SRE_TEST_POSTGRES_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre_test" \
.venv/bin/python -m pytest -q
# 246 passed, 92.63% coverage (2026-12-28 completion audit)
```

What the E2E file (`tests/e2e/test_kind_e2e.py`) exercises against kind:

- Verifies the configured context is not `kind-ai-autonomy-demo` and that `web` and
  `crash-demo` deployments exist in `agentic-sre-demo`.
- Runs the full HTTP workflow with the real `LazyKubernetesGateway`: real evidence
  collection, real deployment patch, rollout wait, real recovery verification and audit
  verification.
- Runs the `crash-demo` negative path: execution succeeds, workload keeps crashing and the
  verifier reports a non-`recovered` outcome (incident not resolved).

## Test inventory and coverage (observed)

Full run as verified by the 2026-12-28 completion audit: **246 passed**, **92.63% branch-aware
coverage** (threshold 90%). The audit describes this as **"246/246 (245 SQLite suite + 1
PostgreSQL integration test executed)"** — i.e. 1 test
(`tests/integration/test_migrations.py::test_postgres_migrations_and_append_only_audit_trigger`)
runs against live PostgreSQL only when `AGENTIC_SRE_TEST_POSTGRES_URL` is set. The audit separately
records the 3 gated kind E2E tests (`AGENTIC_SRE_RUN_KIND_E2E=1`) as executed; whether they are
counted inside the 246 is not stated by the audit and is therefore not claimed here. Default run
without cluster/PostgreSQL env vars skips 4 tests (3 kind E2E, 1 PostgreSQL migration test); its
exact pass count and coverage were **not re-verified** in this refresh (the last observed values,
220 passed / 91.53%, are historical).

| Test file | Tests (per-file counts from the 2026-12-27 full run — historical; the 2026-12-28 audit total is 246) |
|---|---|
| `tests/api/test_auth.py` | 19 |
| `tests/api/test_health.py` | 6 |
| `tests/api/test_regressions.py` | 3 (added to inventory 2026-12-28) |
| `tests/api/test_workflow_api.py` | 23 |
| `tests/e2e/test_kind_e2e.py` | 3 |
| `tests/execution/test_executor.py` | 25 |
| `tests/integration/test_manifests.py` | 9 |
| `tests/integration/test_migrations.py` | 4 |
| `tests/policy/test_policy.py` | 49 |
| `tests/recovery/test_recovery.py` | 18 |
| `tests/security/test_request_context.py` | 4 |
| `tests/unit/test_audit.py` | 5 |
| `tests/unit/test_config.py` | 8 |
| `tests/unit/test_llm.py` | 22 |
| `tests/unit/test_logging.py` | 2 |
| `tests/unit/test_metrics.py` | 3 |
| `tests/unit/test_redaction.py` | 5 |
| `tests/unit/test_security.py` | 19 |

## Negative scenarios in automated tests

In addition to `demonstration.py`, the following are covered by pytest:

- Approval validation: wrong plan/approval pair, pending/rejected approval, self-approval,
  expired approvals at decision and execution time, plan hash tampering before approval
  decision and before execution, duplicate approval use and duplicate idempotency key.
- Execution safety: unknown/extra parameters, disallowed namespaces, missing rollback
  revision, gateway unavailability, timeout, retry bounds, idempotency persistence.
- Recovery verification: all four outcomes (`recovered`, `partially_recovered`,
  `not_recovered`, `verification_failed`) including non-applicable checks and terminating
  pods.
- Auth/RBAC: missing/invalid token 401, role-specific 403s, production missing-token 503
  while health stays up, correlation ID echo/generation.
- Audit: tamper detection over HTTP/DB, append-only PostgreSQL trigger (migration test).
- API validation errors and 404s; prompt-injection detection and redaction in evidence,
  audit, and investigation output.

## Known limitations of the demo/test environment

- No local Ollama daemon is installed; Ollama unavailability and fallback are verified, and
  the fake provider is used for deterministic success cases.
- No Jenkins controller is available; Jenkinsfile was structurally validated only.
- `trivy image` reports base-image OS CVEs with no fixed package versions and a setuptools CVE
  flagged by Trivy despite `pip show setuptools` reporting it is not installed in the runtime
  image; see `docs/TEST_RESULTS.md`.
