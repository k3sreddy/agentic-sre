# Agentic SRE – Autonomous Infrastructure Operations Platform

Agentic SRE is a modular platform for investigating Kubernetes incidents with AI assistance and
executing only policy-authorized, human-approved remediation actions. It is being built as a
portfolio-grade Staff Infrastructure/SRE project with explicit safety, audit and observability
boundaries.

> **Current status:** Phase 1 (foundation and health API). Investigation, remediation and
> Kubernetes integrations are planned and are not implemented yet.

## Phase 1 scope

- Python project, dependency lock and project-local virtual environment
- Typed environment configuration
- Structured JSON logging with request correlation IDs
- FastAPI application factory with `GET /health`, `GET /health/live` and `GET /health/ready`
- Safe error responses that do not leak exception details
- Dockerfile and hardened Docker Compose service
- Unit, API and request-context tests
- Architecture, implementation plan, security model and decision records

## Prerequisites

- Python 3.12–3.15 (local development currently uses 3.14; override with `make install PYTHON=python3.12` if needed)
- [Poetry](https://python-poetry.org/) 2.x
- Docker with Docker Compose **>= 2.24** for container workflows. `docker-compose.yml` uses
  `env_file` with `path`/`required`, which older Compose releases reject. The local environment in
  which Phase 1 was verified recorded Docker Compose v5.3.0 (`docs/TEST_RESULTS.md`); any release
  that supports `env_file.path`/`required` should behave the same.
- `curl` for the verification commands shown below
- GNU Make (optional; commands can be run directly with `poetry run`)

## Local setup

```bash
cp .env.example .env
poetry check --lock
make install
make check
make run
```

`poetry check --lock` confirms `poetry.lock` still matches `pyproject.toml` before installing.
`make install` runs `poetry env use python3.14` and `poetry install`, which creates the
project-local virtual environment described in `poetry.toml`.

`make run` starts `python -m agentic_sre.api.main`, which works regardless of whitespace
or special characters in the repository path.

The API listens on `http://127.0.0.1:8000` by default. In another terminal:

```bash
curl -sS http://127.0.0.1:8000/health
curl -sS http://127.0.0.1:8000/health/live
curl -sS http://127.0.0.1:8000/health/ready
```

`GET /health` is a sanitized alias of liveness for callers that expect a single health path;
it returns the same static payload and performs no dependency checks.

Interactive OpenAPI documentation is available at <http://127.0.0.1:8000/docs> outside
production. `/docs` and `/openapi.json` are not registered when
`AGENTIC_SRE_ENVIRONMENT=production`. Redoc (`/redoc`) is never registered in any
environment.

### Using the virtual environment directly

```bash
poetry env info --path
poetry run ruff check .
poetry run ruff format --check .
poetry run mypy src
poetry run pytest
```

`make check` runs lint, formatting, type checking and tests.

### Docker Compose

```bash
docker compose config
docker compose up --build -d
docker compose ps                                  # api should report healthy
curl -sS http://127.0.0.1:8000/health
curl -sS http://127.0.0.1:8000/health/live
curl -sS http://127.0.0.1:8000/health/ready
docker compose logs -f api
docker compose down
```

The Makefile wraps the same steps: `make up` (`docker compose up --build -d`), `make logs`
(`docker compose logs -f api`) and `make down` (`docker compose down`).

Container behaviour:

- Runs as UID/GID `10001`, with a read-only root filesystem, dropped capabilities and
  `no-new-privileges`. No credentials are required for Phase 1.
- Compose sets `AGENTIC_SRE_API_HOST=0.0.0.0` and `AGENTIC_SRE_API_PORT=8000` for the service, so the
  published loopback port reaches the API even though `.env.example` keeps the local default
  `127.0.0.1`.
- `AGENTIC_SRE_ENVIRONMENT` is not set by Compose, so the container runs as `development`:
  `/docs` and `/openapi.json` are reachable on the loopback-published port. Set
  `AGENTIC_SRE_ENVIRONMENT=production` (for example in `.env` or the service environment) to
  disable both routes inside the container.
- The published port is loopback-only and can be overridden with the Compose interpolation
  variable `AGENTIC_SRE_HOST_PORT` (default `8000`), for example
  `AGENTIC_SRE_HOST_PORT=8080 docker compose up --build -d`.
- If port 8000 is already in use (for example by `make run`), either stop the other process or
  publish a different loopback port with `AGENTIC_SRE_HOST_PORT`; the container always listens on
  port `8000` internally.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Health alias of liveness; no dependency checks |
| `GET` | `/health/live` | Liveness probe; no dependency checks |
| `GET` | `/health/ready` | Readiness probe; currently only the application check |
| `GET` | `/docs` | Swagger UI in non-production environments |
| `GET` | `/openapi.json` | OpenAPI schema in non-production environments |

Redoc is never registered, and `/docs` plus `/openapi.json` are absent when
`AGENTIC_SRE_ENVIRONMENT=production`.

Every HTTP response includes an `X-Request-ID` header. A client-supplied value is echoed only if
it matches a restricted character set and length; otherwise a new UUID is generated.

## Configuration

Settings are loaded from environment variables prefixed with `AGENTIC_SRE_`, plus an optional
`.env` file. See `.env.example`.

Application settings (`agentic_sre.core.config.Settings`):

| Variable | Default | Description |
|---|---|---|
| `AGENTIC_SRE_ENVIRONMENT` | `development` | `development`, `test` or `production` |
| `AGENTIC_SRE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |
| `AGENTIC_SRE_LOG_JSON` | `true` | Emit JSON logs instead of console output |
| `AGENTIC_SRE_API_HOST` | `127.0.0.1` | API bind host |
| `AGENTIC_SRE_API_PORT` | `8000` | API bind port |

Compose-only variable (read by `docker-compose.yml`, not an application `Settings` field and not
required for local Python runs):

| Variable | Default | Description |
|---|---|---|
| `AGENTIC_SRE_HOST_PORT` | `8000` | Loopback host port published for the `api` container. Does not change the container's internal port (`8000`) or any `Settings` value. |

No secrets or database credentials are configured or required in Phase 1.

## Repository layout

```text
src/agentic_sre/        Backend packages (api, core, agents, integrations, domain, ...)
tests/                  Unit, API, security and future integration/E2E tests
docs/                   Architecture, status, implementation plan, security model and ADRs
docker-compose.yml      Local development stack
Dockerfile              Hardened backend image
docker/                 Container helper assets placeholder (later phases)
infrastructure/         Terraform, Helm and Kubernetes assets (later phases)
automation/             Ansible and operator scripts (later phases)
jenkins/                Jenkins shared library (later phase)
dashboard/              Web dashboard (later phase)
```

Planned components are present as placeholders so the documented layout exists in the repository:
empty Python package markers under `src/agentic_sre/` (described in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)) and `.gitkeep` files in the empty deployment,
automation, dashboard and future test directories.

## Documentation

- [Project status](docs/PROJECT_STATUS.md)
- [Phase 1 acceptance report](docs/PHASE_1_ACCEPTANCE_REPORT.md)
- [Phase acceptance record](docs/PHASE_ACCEPTANCE.md)
- [Implementation plan](docs/IMPLEMENTATION_PLAN.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Agent workflow and OpenCode roles](docs/AGENT_WORKFLOW.md)
- [Security model](docs/SECURITY_MODEL.md)
- [Decision log](docs/DECISIONS.md)
- [Test results](docs/TEST_RESULTS.md)
- [Architecture decision records](docs/ADR/)

## Current limitations

- Only health endpoints exist; no alert ingestion, persistence, Kubernetes access, AI agents,
  approvals, remediation or dashboard.
- Readiness does not check PostgreSQL or Redis because those integrations are introduced in
  Phase 2.
- Observability exporters/metrics and Jenkins pipelines are later phases.
- No production-readiness claim is made.

## Safety boundary

Phase 1 has no Kubernetes credentials or write path. Future write actions must pass deterministic
policy evaluation and approval requirements; LLM output will never be executed directly.
