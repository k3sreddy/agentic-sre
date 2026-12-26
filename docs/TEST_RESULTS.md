# Test Results

**Last verified:** 2026-12-26  
**Scope:** Phase 1 only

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
| Kubernetes | Not used in Phase 1; existing unrelated `ai-autonomy-demo` kind cluster was not touched |

## Quality gate results

| Command | Result |
|---|---|
| `poetry lock` | Passed; `poetry.lock` generated |
| `poetry install` | Passed; dependencies installed in project-local `.venv` |
| `make check` | Passed |
| `poetry run ruff check .` | Passed: `All checks passed!` |
| `poetry run ruff format --check .` | Passed: `54 files already formatted` |
| `poetry run mypy src` | Passed: `Success: no issues found in 29 source files` |
| `poetry run pytest` | Passed: **20 passed**, **90.00% coverage**, 0 warnings; required threshold 90% |
| `poetry run pre-commit validate-config` | Passed (configuration valid; hooks not run against staged files because no commits were requested) |
| `docker compose config --quiet` | Passed; service `api` resolves |
| `docker compose build api` | Passed; multi-stage image built |
| `docker compose up -d` + healthcheck | Passed; container reached `healthy` |
| Container runtime inspection | User `10001:10001`, read-only root filesystem `true`, capabilities dropped `[ALL]`; container removed after verification |

### Test inventory

```text
tests/api/test_health.py                 6 tests
tests/security/test_request_context.py   4 tests
tests/unit/test_config.py                7 tests
tests/unit/test_logging.py               2 tests
```

Coverage is scoped to implemented packages (`agentic_sre.api`, `agentic_sre.core`);
planned package markers are not counted. `api/main.py` is not omitted from coverage (the file-level
omit was removed so the entrypoint is measured); it currently shows 0% coverage because no test
exercises the `if __name__ == "__main__"` entrypoint.

## Live API verification

Local process command: `poetry run python -m agentic_sre.api.main`

| Check | Result |
|---|---|
| `GET /health/live` | `200 OK`, `{"status":"ok","service":"agentic-sre-api","version":"0.1.0"}`, UUID `X-Request-ID` header |
| `GET /health/ready` | `200 OK`, checks `{"application":"ok"}` |
| `GET /health` | `200 OK`, `{"status":"ok","service":"agentic-sre-api","version":"0.1.0"}`, UUID `X-Request-ID` header |
| Structured logs | JSON startup, request and shutdown records emitted to stdout |
| Uvicorn startup | Successful; Uvicorn logs routed through the same structured JSON pipeline |

Docker Compose verification:

| Check | Result |
|---|---|
| `GET http://127.0.0.1:8000/health/ready` from container | `200 OK` |
| Docker health status | `healthy` |
| Container removed and port 8000 released | Yes |

## OpenCode agent configuration validation

Performed after Phase 1 verification; no application code or test files changed.

| Check | Result |
|---|---|
| `opencode --version` | `v2.6.7` |
| `opencode debug agents` | Loaded `orchestrator` (`mode: primary`) and `architect`, `python-engineer`, `kubernetes-engineer`, `security-engineer`, `qa-engineer` (`mode: subagent`) with expected permission rules |
| `opencode debug config` | Project config source `.opencode/opencode.jsonc` loaded with `default_agent: orchestrator` and `instructions: ["docs/AGENT_WORKFLOW.md"]` |
| JSON validation of `.opencode/opencode.jsonc` | Valid JSON |
| `make check` rerun | Passed: Ruff lint/format, mypy (29 files) and 20 tests at 90.00% coverage |

Role definitions and permission model are documented in
[AGENT_WORKFLOW.md](AGENT_WORKFLOW.md). The configuration was loaded and validated; no
specialist subagent was invoked against production or cluster infrastructure.

## Security checks executed

| Scan | Scope | Result |
|---|---|---|
| `gitleaks detect --source . --no-git --no-banner --redact --max-target-megabytes 1` | Working tree | No leaks found |
| `semgrep scan --config p/python --metrics=off --error --exclude .venv --exclude .git src tests` | 29 Python files, 151 rules | 0 findings |
| `trivy config --severity HIGH,CRITICAL ... .` | IaC configs (Dockerfile reported as target) | 0 high/critical misconfigurations |

Not yet executed because the corresponding artifacts do not exist: image vulnerability scan, SBOM
generation, Kubernetes manifest/Helm scanning, RBAC tests, prompt-injection tests, integration/E2E
tests.

## Failures encountered and resolved

1. **Console entrypoint failed in the local path.**  
   The generated console script’s shebang broke because the repository path contains spaces. The
   initial command was therefore unavailable until an entrypoint was added, and then failed as a bad
   interpreter. Resolution: removed reliance on a console script and run
   `python -m agentic_sre.api.main` locally and in the image.

2. **Container image could not import `agentic_sre`.**  
   Poetry’s editable install referenced `/build/src`, which was not copied to the runtime stage.
   Resolution: install locked runtime dependencies with `poetry install --no-root`, then install the
   project non-editably with `pip install --no-deps .`. Rebuilt, started and verified `healthy`.

3. **Starlette TestClient emitted an `httpx` deprecation warning.**  
   Resolution: replaced the development dependency `httpx` with `httpx2`, regenerated the lock file
   and reinstalled. Final pytest run has no warnings.

## Reproducibility commands

```bash
poetry env use python3.14
poetry install
make check
docker compose build api
docker compose up -d
curl -sS http://127.0.0.1:8000/health/live
docker compose down
```

## Reproducibility blocker

**Git repository has zero commits.** `git rev-parse --verify HEAD` fails with "Needed a single
revision"; `git ls-files` returns 0 entries. A fresh `git clone` produces an empty working tree
with no project source code, configuration, or tests. This is a mandatory criterion blocker
preventing Phase 1 from being accepted. An initial commit must be authorized and created to
enable reproducibility from a clean clone.
