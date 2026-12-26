# ADR-0005: FastAPI, typed settings, structured logging and module entrypoint

- **Status:** Accepted
- **Date:** 2026-12-26
- **Implementation:** Implemented in Phase 1

## Context

Phase 1 needs a small, typed backend foundation that can be tested without Docker or external
services and hardened in a container. The repository path in local development contains spaces and
non-ASCII characters, which breaks generated console-script shebangs in a virtualenv.

## Decision

- Use FastAPI with an application factory (`create_app`) so tests can inject settings and routes
  have a clear composition root. API lifecycle is handled with a lifespan context.
- Use `pydantic-settings` with the `AGENTIC_SRE_` prefix, strict literal validation for environment
  and log level, frozen settings and an optional `.env` file. No secrets are configured in Phase 1.
- Use structured logging through structlog and the standard library `ProcessorFormatter`, with JSON
  output by default and console output available for development. Uvicorn uses the configured root
  logging pipeline.
- Use ASGI middleware to validate or generate `X-Request-ID`, bind request context for logs and
  return the ID on responses. Unhandled exceptions return a generic 500 body and log details
  server-side only.
- Run locally and in containers with `python -m agentic_sre.api.main` rather than a generated
  console script. Bind to `127.0.0.1` by default and to `0.0.0.0` only inside the container.
- Disable interactive docs and OpenAPI routes in production by default.
- Use a multi-stage, non-root image with a read-only root filesystem in Compose; build runtime
  dependencies from the lock file.

## Consequences

- Tests can construct an app with `Settings(environment="test")` and no network access.
- Structured logs are consistent across application and server messages; request bodies and headers
  are not logged.
- No console script is installed; deployment documentation and commands use module invocation.
- Users who need `/docs` in a locked-down environment must explicitly override the environment or
  extend the app; production docs are off by default.
