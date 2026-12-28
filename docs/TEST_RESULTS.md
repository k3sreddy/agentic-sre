# Test Results

**Last verified:** 2026-12-28 (independent completion audit)  
**Scope:** Project foundation + Stages 1–9 (full tree)

> Historical Phase 1 verification (2026-12-26) is preserved at the bottom of this file under
> "Historical record"; its blocker (empty git repository) is resolved.

## Environment

| Item | Value |
|---|---|
| Platform | macOS arm64 (Darwin), Apple Silicon |
| Repository path | Contains spaces and a non-ASCII en dash; no production credentials |
| Python | 3.14.11 (project-local `.venv`) |
| Poetry | 2.5.3 |
| Docker | 29.10.2 |
| Docker Compose | v5.3.0 |
| Docker resources | 8 CPU, 8 GB RAM |
| Kubernetes | kind cluster `kind-agentic-sre` (namespace `agentic-sre-demo`) used for the demo and gated E2E tests; the unrelated `ai-autonomy-demo` cluster is never touched |

## Quality gate results (2026-12-28 completion audit)

| Command | Result |
|---|---|
| `poetry run ruff check .` | Passed (71 files) |
| `poetry run ruff format --check .` | Passed (71 files) |
| `poetry run mypy src` | Passed — no issues in 51 source files |
| `poetry run pytest` | **246/246 passed**, **92.63% coverage** (gate ≥90%) |
| `semgrep scan --config p/python ...` | 0 findings |
| `gitleaks detect ...` | No leaks |
| `trivy config ...` | 0 misconfigurations |
| `trivy fs ...` (poetry.lock) | 0 findings |
| Jenkinsfile validation | `scripts/validate_jenkinsfile.py` passed — 14 stages, **static validation only** (no Jenkins server exists) |

### Test execution model (important wording nuance)

- Suite fixtures strip `AGENTIC_SRE_*` environment variables and run on **in-memory SQLite**.
- With `AGENTIC_SRE_TEST_POSTGRES_URL` set, 1 additional integration test —
  `tests/integration/test_migrations.py::test_postgres_migrations_and_append_only_audit_trigger` —
  runs against **live PostgreSQL**.
- Honest wording: **"246/246 (245 SQLite suite + 1 PostgreSQL integration test executed)"**.
- PostgreSQL is additionally proven live via the Docker Compose stack HTTP evidence
  (`/health/ready` → `database ok`, `redis ok`).
- Kind E2E tests (3, in `tests/e2e/test_kind_e2e.py`) are gated behind
  `AGENTIC_SRE_RUN_KIND_E2E=1` and run against `kind-agentic-sre`; the completion audit records
  them as executed.

Reproduction of the full gated run:

```bash
AGENTIC_SRE_RUN_KIND_E2E=1 \
AGENTIC_SRE_TEST_POSTGRES_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre_test" \
.venv/bin/python -m pytest -q
```

## Test inventory (files)

```text
tests/api/test_auth.py
tests/api/test_health.py
tests/api/test_regressions.py
tests/api/test_workflow_api.py
tests/e2e/test_kind_e2e.py            (3 tests; gated behind AGENTIC_SRE_RUN_KIND_E2E=1)
tests/execution/test_executor.py
tests/integration/test_manifests.py
tests/integration/test_migrations.py  (4 tests; 1 gated behind AGENTIC_SRE_TEST_POSTGRES_URL)
tests/policy/test_policy.py
tests/recovery/test_recovery.py
tests/security/test_request_context.py
tests/unit/test_audit.py
tests/unit/test_config.py
tests/unit/test_llm.py
tests/unit/test_logging.py
tests/unit/test_metrics.py
tests/unit/test_redaction.py
tests/unit/test_security.py
```

The audit total is **246 collected tests**. A per-file collected-count breakdown for the
2026-12-28 run was not re-derived during this documentation refresh and is therefore not claimed
(per-file counts from the earlier 2026-12-27 run are preserved in
[DEMO_AND_E2E.md](DEMO_AND_E2E.md) and are historical).

## Demonstration and E2E

- **13/13** demo scenarios passed against kind cluster `kind-agentic-sre`; persisted results and
  the full scenario table are in `docs/demo-results.json` (generated 2026-12-28, `total: 13,
  passed: 13, failed: 0`) and [DEMO_AND_E2E.md](DEMO_AND_E2E.md).
- Kind E2E: 3 tests in `tests/e2e/test_kind_e2e.py` (cluster isolation check, full recovery
  workflow with the real `LazyKubernetesGateway`, and the `crash-demo` non-recovery negative path).

## Docker Compose verification

| Check | Result |
|---|---|
| `docker compose config --quiet` | Passed |
| Services | `api`, `postgres`, `redis` all report **healthy** |
| `GET /health/ready` | `200 OK` with `database ok`, `redis ok` |

## Independent review outcomes (2026-12-28)

| Review | Outcome |
|---|---|
| QA | APPROVE |
| Python | APPROVE WITH FINDINGS |
| Kubernetes | APPROVE WITH FINDINGS |
| Architect | ACCEPT WITH FINDINGS |
| Security | APPROVE WITH FINDINGS (no BLOCKERs) |

## Known follow-ups recorded by the audit

- **M-1** redaction compound-key gap — fix in progress (2026-12-28).
- **W1–W7** code weaknesses: W1 no stuck-`running` execution reaper; W2 non-atomic approval
  decision write; W3 external I/O inside transactions; W4 no incident state machine; W5 no evidence
  recency re-check at execution; W6 O(n) audit verify; W7 self-approval is username-equality only.
- **L-1/L-4/L-8** pre-production requirements: API rate limiting; SQLite-in-kind audit limitation;
  CI scope gaps (no trivy fs/config gate in the pipeline, SAST only covers `src/`, gitleaks
  `--no-git`, shared library `@main`).
- `trivy image` reports base-image OS CVEs with no fixed package versions and a setuptools CVE
  flagged by Trivy despite `pip show setuptools` reporting it is not installed in the runtime image
  (observed earlier; history below).

## Reproducibility commands

```bash
poetry install
poetry run ruff check .
poetry run ruff format --check .
poetry run mypy src
poetry run pytest
bash scripts/run_kind_demo.sh
docker compose up --build -d
curl -sS http://127.0.0.1:8000/health/ready
docker compose down
```

## Historical record — Phase 1 verification (2026-12-26, superseded)

The following is the original Phase 1 record, retained for history. It is **superseded** by the
2026-12-28 results above; numbers such as "20 passed / 90.00% coverage" and the empty-repository
blocker no longer describe the current tree (the blocker was resolved when commits were created).

**Original Phase 1 quality gates (2026-12-26):** `poetry lock`, `poetry install`, `make check`,
ruff check/format (54 files), mypy (29 source files), pytest **20 passed / 90.00% coverage**,
`pre-commit validate-config`, `docker compose config/build/up` with container `healthy`,
container runtime inspection (UID/GID 10001, read-only root filesystem, all capabilities dropped).

**Original test inventory (Phase 1):** `tests/api/test_health.py` (6),
`tests/security/test_request_context.py` (4), `tests/unit/test_config.py` (7),
`tests/unit/test_logging.py` (2).

**Original security checks (Phase 1):** gitleaks (working tree) no leaks; semgrep p/python over
29 Python files — 0 findings; trivy config — 0 high/critical.

**Original failures encountered and resolved (still-valid history):**

1. **Console entrypoint failed in the local path.** The generated console script's shebang broke
   because the repository path contains spaces. Resolution: run `python -m agentic_sre.api.main`
   locally and in the image.
2. **Container image could not import `agentic_sre`.** Poetry's editable install referenced
   `/build/src`, which was not copied to the runtime stage. Resolution: install locked runtime
   dependencies with `poetry install --no-root`, then install the project non-editably with
   `pip install --no-deps .`.
3. **Starlette TestClient emitted an `httpx` deprecation warning.** Resolution: replaced the
   development dependency `httpx` with `httpx2`, regenerated the lock file and reinstalled.

**Original reproducibility blocker (RESOLVED):** as of 2026-12-26 the git repository had zero
commits, so `git clone` produced an empty working tree and Phase 1 was recorded NOT ACCEPTED in
`docs/PHASE_ACCEPTANCE.md` and `docs/PHASE_1_ACCEPTANCE_REPORT.md`. The 2026-12-28 completion
audit verified all acceptance criteria against the shipped tree; this blocker is historical.
