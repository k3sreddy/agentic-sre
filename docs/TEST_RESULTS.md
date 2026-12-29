# Test Results

**Last verified:** 2026-12-29 (full validation re-run)  
**Scope:** Project foundation + Stages 1–9 plus local-only platform components
(Ollama, Helm, Terraform, Ansible, Jenkins); historical Phase 1 blocker resolved.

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
| Local platform services (Compose optional profiles) | ollama on `127.0.0.1:11434`; jenkins on `127.0.0.1:8088` |

## Quality gate results (2026-12-29 full validation re-run)

| Command | Result |
|---|---|
| `.venv/bin/ruff check .` | Passed (108 files) |
| `.venv/bin/ruff format --check .` | Passed (108 files) |
| `.venv/bin/mypy src` | Passed — no issues in 51 source files |
| `.venv/bin/python -m pytest -q` (gated full run) | **268/268 passed**, **92.65% coverage** (gate ≥90%; 92.71% on an identical rerun — coverage of a few conditional E2E branches varies by run) |
| `semgrep scan --config p/python src` | 0 findings (151 rules, 51 files) |
| `gitleaks detect --no-git --redact --source .` | No leaks |
| `trivy config --severity HIGH,CRITICAL infrastructure` | 0 misconfigurations |
| `trivy fs --severity HIGH,CRITICAL --scanners vuln .` | 0 findings (poetry.lock) |
| `.venv/bin/pip-audit --desc on` | No known vulnerabilities found |
| `.venv/bin/python scripts/validate_jenkinsfile.py Jenkinsfile` | Passed — Jenkinsfile validation passed |
| `helm lint --strict infrastructure/helm/agentic-sre` | 1 chart linted, 0 failures (1 informational icon) |
| `helm template agentic-sre infrastructure/helm/agentic-sre` | 14 rendered resources |
| `cd infrastructure/terraform && terraform fmt -check -recursive && terraform validate && terraform plan` | Clean; `No changes` |
| `cd automation/ansible && ansible-playbook -i inventory/hosts.ini site.yml` | ok=14 changed=0 failed=0 |
| Local Jenkins build 5 (`agentic-sre-pipeline`) | **SUCCESS** |

### Test execution model (important wording nuance)

- Suite fixtures strip `AGENTIC_SRE_*` environment variables and run on **in-memory SQLite**.
- With `AGENTIC_SRE_TEST_POSTGRES_URL` set, 1 additional integration test —
  `tests/integration/test_migrations.py::test_postgres_migrations_and_append_only_audit_trigger` —
  runs against **live PostgreSQL**.
- Honest wording: **"268/268 (245 SQLite suite + 1 PostgreSQL integration test + 22 additional
  unit/integration tests added in the 2026-12-29 verification)"**.
- PostgreSQL is additionally proven live via the Docker Compose stack HTTP evidence
  (`/health/ready` → `database ok`, `redis ok`).
- Kind E2E tests (3, in `tests/e2e/test_kind_e2e.py`) are gated behind
  `AGENTIC_SRE_RUN_KIND_E2E=1` and run against `kind-agentic-sre`; the completion audit records
  them as executed.
- **Observed timing note:** one full-suite run on 2026-12-29 initially reported a transient
  timing failure in
  `test_unhealthy_crash_demo_is_not_marked_recovered`; isolated rerun and subsequent full rerun
  both passed. No code change was required.

Reproduction of the full gated run:

```bash
AGENTIC_SRE_RUN_KIND_E2E=1 \
AGENTIC_SRE_TEST_POSTGRES_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre_test" \
.venv/bin/python -m pytest -q
```

## Test inventory (files)

```text
tests/api/test_auth.py                  (22)
tests/api/test_health.py                (6)
tests/api/test_regressions.py           (3)
tests/api/test_workflow_api.py          (26)
tests/e2e/test_kind_e2e.py              (3; gated behind AGENTIC_SRE_RUN_KIND_E2E=1)
tests/execution/test_executor.py        (27)
tests/integration/test_manifests.py     (16; Helm/Compose/Terraform/Ansible/Jenkins/Prometheus+Grafana+Alertmanager/exporters)
tests/integration/test_migrations.py    (4; 1 gated behind AGENTIC_SRE_TEST_POSTGRES_URL)
tests/policy/test_policy.py             (55)
tests/recovery/test_recovery.py         (20)
tests/security/test_request_context.py  (4)
tests/unit/test_audit.py                (5)
tests/unit/test_config.py               (9; incl. ollama_num_threads)
tests/unit/test_llm.py                  (23; Ollama num_thread + provider selection)
tests/unit/test_logging.py              (2)
tests/unit/test_metrics.py              (4)
tests/unit/test_redaction.py            (19)
tests/unit/test_security.py             (20)
```

Collected total: **268** across 18 files (verified 2026-12-29). Several files use parametrization,
so function counts are lower than test counts.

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
| Services | `api`, `postgres`, `redis`, `ollama`, `jenkins` all report **healthy** |
| `GET /health/ready` (port 8000) | `200 OK` with `database ok`, `redis ok` |
| `GET /health/ready` via host API (port 8001, Ollama env) | `200 OK` |
| Jenkins `GET /login` (port 8088) | `200 OK` (JCasC job `agentic-sre-pipeline` present) |

## Live Ollama investigation results (2026-12-29)

Saved artifacts:
- `/private/var/folders/9j/70_bk0y56597jl_146w8w3r80000gn/T/opencode/ollama_investigation.json`
  (host API 8001, incident `ollama-live-20261229-004214`):
  `success: true`, `provider: ollama`, `model_name: llama3.2:1b`, confidence `0.9`, 3 valid
  citations, latency `87.36 s`.
- `/private/var/folders/9j/70_bk0y56597jl_146w8w3r80000gn/T/opencode/ollama_investigation_compose.json`
  (Compose API 8000 → `ollama` service): `success: true`, confidence `0.9`, valid citations,
  latency `49.30 s`.
- `qwen2.5:0.5b` was pulled but not used; `llama3.2:1b` is the configured model.

## Local Jenkins sandbox build result (2026-12-29)

Build 5 of job `agentic-sre-pipeline` (controller on `127.0.0.1:8088`, real `Jenkinsfile`,
checkout from mounted snapshot `7e65f2e`/`8d9c678` at `/source`): **SUCCESS**.
Stages all passed: checkout, install dependencies, lint/format, type check, unit/API tests
(245 passed), database integration tests (16 passed, 2 skipped), SAST semgrep (0 findings),
secret scan gitleaks (no leaks), dependency scan pip-audit (no known vulns), image build,
container scan trivy (clean), manifest validation kubeconform (14/14 valid) + Jenkinsfile
validation passed, optional kind integration skipped (`RUN_KIND_INTEGRATION=false`).
Note: `/source` checkout clones committed HEAD `0984000`, so uncommitted new changes are not in
a normal job run unless a local snapshot repository is mounted (as done for the verification).

## Local monitoring stack verification (2026-12-29)

`docker compose --profile monitoring up -d` (Prometheus `127.0.0.1:9090`, Grafana
`127.0.0.1:3000`, Alertmanager `127.0.0.1:9093`, node exporter `127.0.0.1:9100`, plus
Compose-network Postgres/Redis exporters) was started against the running API:

| Check | Result |
|---|---|
| `docker compose ps` | `prometheus`, `grafana`, `alertmanager` **healthy**; `node-exporter`, `postgres-exporter`, `redis-exporter` running; `prometheus_data`/`grafana_data`/`alertmanager_data` volumes created |
| Prometheus `/-/healthy` | `200` |
| Prometheus `/api/v1/targets` | all 5 jobs `health=up`, no `lastError`: `agentic-sre-api`, `alertmanager`, `node-exporter`, `postgres-exporter`, `redis-exporter` |
| Prometheus `/api/v1/rules` | both groups (`agentic-sre-api`, `agentic-sre-infra`) loaded; 6 rules, all `inactive` (healthy) |
| Prometheus `query=up` | 5 series all `= 1` |
| Prometheus `query=agentic_sre_http_requests_total` | 6 series with `method`/`path`/`status` labels (e.g. `GET /health/ready 200`, `GET /health 200`) |
| Prometheus `query=redis_up` / `pg_up` | both `= 1` (exporters reachable) |
| Prometheus `query=node_memory_MemAvailable_bytes` | sample present (Docker Desktop VM) |
| `amtool check-config alertmanager.yml` | `SUCCESS` (1 route, 1 inhibit rule, 1 receiver) |
| **End-to-end alert exercise** | `docker compose stop api` → `AgenticSREApiTargetDown` `pending` → `firing`; alert present in Alertmanager `/api/v2/alerts` (state `active`); `docker compose start api` → target back `up` → alert **resolved and removed** from Alertmanager |
| Grafana `/api/health` | `database: ok`, version `11.2.0` |
| Grafana `/api/datasources` | `Prometheus` → `http://prometheus:9090` |
| Grafana `/api/search` | folder `Agentic SRE`; dashboards `Agentic SRE — Local overview` and `Agentic SRE — Infrastructure & alerts` |

Config/asset assertions are covered by
`tests/integration/test_manifests.py::test_monitoring_profile_is_local_only_and_scrapes_api_metrics`
and `tests/integration/test_manifests.py::test_monitoring_alerting_and_exporters_are_local_only`.

Note: node-exporter reports the Docker Desktop **Linux VM**, not macOS host metrics, and mounts
`/proc` and `/sys` read-only — a `/` rootfs bind mount is rejected by Docker Desktop
(`path / is mounted on / but it is not a shared or slave mount`) and was therefore omitted.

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
