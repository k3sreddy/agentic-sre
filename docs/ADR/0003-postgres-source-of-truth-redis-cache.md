# ADR-0003: PostgreSQL source of truth, Redis non-authoritative cache

- **Status:** Accepted
- **Date:** 2026-12-26
- **Implementation:** Partially implemented as of 2026-12-28 (audited) — the original note
  *"Planned for Phase 2 and later"* is **stale**: PostgreSQL persistence, the audit trail and the
  append-only audit trigger are implemented (`persistence/models.py`, `persistence/migrate.py`,
  SQLite/PostgreSQL tests, Compose postgres/redis services, `/health/ready` database check).
  **Not implemented:** the transactional outbox and `FOR UPDATE SKIP LOCKED` leased job dispatch;
  Redis exists in Compose but the durable rate-limit/dedupe fast-path usage is not implemented.
  Rate limiting itself does not exist in `src/`.

## Context

Incident handling needs durable state, audit records, concurrency control and a work queue that can
survive process crashes. Redis is useful for low-latency suppression and rate-limit checks, but a
cache loss must not lose incidents or approve actions.

## Decision

- PostgreSQL stores incidents, alerts, evidence, plans, approvals, executions, audit events and a
  transactional outbox.
- Workers claim outbox jobs using leases and `FOR UPDATE SKIP LOCKED`. Handlers are at-least-once
  and operations are idempotent.
- Redis, when introduced, is limited to short-lived deduplication acceleration, caching and
  rate-limit fast paths. Durable uniqueness constraints and approval/execution counters are enforced
  in PostgreSQL.
- Audit events are insert-only for the runtime database role, with separate migration ownership.

## Consequences

- Losing Redis does not lose incidents, approvals or audit history, and cannot authorize an action.
- Queue processing requires lease and idempotency discipline in every handler.
- PostgreSQL becomes the primary recovery dependency; backup and restore drills are mandatory.
- The deployment has one fewer authoritative state store to reconcile.
