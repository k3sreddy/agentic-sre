# ADR-0001: Modular monolith with role-separated processes

- **Status:** Accepted
- **Date:** 2026-12-26
- **Implementation:** Partially implemented as of 2026-12-28 — the modular monolith package
  layout, API and workflow/executor code exist and are audited, but the **role-separated processes
  are NOT implemented**: one process and one Kubernetes service account currently hold both API and
  executor roles. Worker/executor process and service-account separation remains planned.

## Context

The platform needs independent, testable agents, a policy engine, an API and an executor, while
remaining easy to run locally and avoiding distributed-system overhead that is not justified by the
workload. The executor is a high-value security boundary: it is the only component that should hold
Kubernetes write permissions. A single process holding read, write, LLM and API credentials would
weaken least privilege.

## Decision

Use one Python package and one container image with separately started runtime roles:

- `api`: REST endpoints, webhook ingestion, approvals and audit queries. No Kubernetes credentials.
- `worker`: deterministic orchestration, investigation, planning, validation and reporting. Read-only
  Kubernetes credentials plus telemetry and LLM access. No write credentials.
- `executor`: approved, allowlisted remediation handlers only. No LLM access. Introduced in Phase 7.

Shared contracts live in `domain/`; database models live in `persistence/`; orchestration lives in
`workflow/`; external adapters live in `integrations/`. Agents are plain typed modules invoked by a
deterministic orchestrator rather than an opaque multi-agent framework.

## Consequences

- Local development and tests exercise one codebase and one dependency lock file.
- The write boundary can be enforced with separate Kubernetes service accounts and deployments.
- Code ownership is clear and circular imports are avoided through the shared domain layer.
- Splitting a role into a separate service later is possible without rewriting domain logic.
- Tests must enforce import boundaries so the executor never imports LLM adapters and the API never
  imports write handlers.
