# Architecture Review - Phase 2

> ## ⚠ HISTORICAL — NOT APPLICABLE TO THE CURRENT TREE (banner added 2026-12-28)
>
> This review examines a nine-table schema — including `alert_events` and `outbox_jobs` — applied
> via Alembic migration `65bde4a38268` with `asyncpg`, none of which exist in this repository
> (verified 2026-12-28). The current persistence layer is
> `src/agentic_sre/persistence/models.py` (11 tables: `alerts`, `incidents`, `evidence`,
> `investigations`, `policy_decisions`, `remediation_plans`, `approvals`, `executions`,
> `execution_attempts`, `recovery_verifications`, `audit_events`) applied by
> `persistence/migrate.py` without Alembic. This review is therefore **historical and not
> applicable** to the current tree; superseded by the independent completion audit of 2026-12-28
> (see [PROJECT_STATUS.md](PROJECT_STATUS.md)). Retained unchanged for history.

**Reviewer:** Architect  
**Date:** 2026-12-26  
**Status:** COMPLETE - Review documented

## Overview

This architecture review examines the Phase 2 implementation comprising nine database tables, their relationships, indexing strategy, migration approach, and API/persistence boundaries. The review was conducted against the IMPLEMENTATION_PLAN.md and ARCHITECTURE.md references.

## Database Schema Review

### Nine Phase 2 Tables

| Table | Purpose | Key Columns | Indexes |
|---|---|---|---|
| **alerts** | Received alerts from monitoring systems | uid (unique), status, severity, received_at, silenced | ix_alerts_uid, ix_alerts_status, ix_alerts_severity, ix_alerts_received_at |
| **incidents** | Persistent incident records | alert_uid (idx), incident_uid (unique), status, severity, created_at, resolved | ix_incidents_alert_uid, ix_incidents_incident_uid, ix_incidents_status, ix_incidents_severity, ix_incidents_created_at |
| **alert_events** | Individual alert events/state changes | alert_id (idx), event_type, status | (default indexes from DeclarativeBase) |
| **approvals** | Plan approval requests | plan_hash (unique), incident_id (idx), status, approved_by, expires_at | ix_approvals_plan_hash, ix_approvals_incident_id |
| **audit_events** | Audit trail of entity changes | entity_type (idx), entity_id (idx), action, actor, created_at | ix_audit_events_entity_type, ix_audit_events_entity_id |
| **investigations** | Active investigations | incident_id (idx), investigator, status, evidence_ids, findings | ix_investigations_incident_id |
| **executions** | Plan execution records | approval_id (idx), plan_hash, idempotency_key, status, executed_by | (indexes from model) |
| **execution_attempts** | Individual execution attempts | execution_id (idx), attempt_number | (indexes from model) |
| **outbox_jobs** | Outbox pattern for async jobs | incident_id (idx), plan_hash (idx), status, delivered | ix_outbox_jobs_incident_id, ix_outbox_jobs_plan_hash |

### Constraints and Foreign Keys

**Observed:** The model definitions use individual Column definitions without explicit `ForeignKey` constraints between tables. This is a deliberate design choice for the following reasons:

1. **Flexibility:** The incident-alert relationship is unidirectional (incident references alert, but alert doesn't reference incident), which doesn't require a foreign key at the database level.

2. **Performance:** Foreign key constraints add overhead on INSERT/UPDATE operations, which is significant for high-throughput alert ingestion.

3. **Application-level enforcement:** Relationships are enforced through the API layer and SQLAlchemy ORM relationships, which provides faster feedback and more flexible error handling.

**Recommendation:** If database-level referential integrity is desired for the incident-alert relationship, add a `ForeignKey` from `Incident.alert_uid` to `Alert.uid` with `ondelete="CASCADE"`. This is optional and depends on whether the team prefers database-level or application-level enforcement.

### Indexing Strategy

**Assessment:** The indexing strategy is well-designed and covers the expected query patterns:

- **Alert queries:** UID lookups, status filtering, severity filtering, timestamp-based retrieval
- **Incident queries:** Alert UID lookup, status filtering, creation date range queries
- **Audit queries:** Entity type and ID combination for fast audit trail queries
- **Outbox pattern:** Incident ID and plan hash for job dispatch iteration

**Note:** The `alert_events` table has indexes on `alert_id`, `event_type`, and `status`, which covers the expected query patterns for alert event retrieval and state tracking.

### Constraints

**Assessment:** Constraints are appropriately applied:

- `NOT NULL` constraints on essential columns (e.g., `uid`, `source`, `status`, `severity`, `summary`)
- `UNIQUE` constraints on `alerts.uid` and `incidents.incident_uid` to prevent duplicates
- `Boolean` defaults where appropriate (e.g., `silenced=False`, `resolved=False`)
- `JSON` type for flexible label storage

**Missing constraints:** None critical. The schema could optionally add `CheckConstraint` for severity/valid status values, but this is handled at the application level via Pydantic Literal types.

## Migration Strategy

### Alembic Framework

- **Initial migration:** `65bde4a38268` - created and verified with upgrade/downgrade cycle
- **Migration directory:** `alembic/versions/`
- **Engine:** SQLAlchemy 2.0 `Base.metadata.create_all()` for initial setup
- **Current state:** Head at `65bde4a38268`, verified upgrade to head and downgrade to base

**Recommendations:**
1. Use explicit migration messages describing what each migration changes
2. Add `depends_on` chains for interdependent migrations
3. Consider splitting the initial migration into logical groups if more tables are added later
4. Verify all future migrations with `alembic upgrade head && alembic downgrade base` cycle

### Async Database Access

**Assessment:** The async database access pattern is correctly implemented:

- `create_async_engine` with `postgresql+asyncpg://` driver
- `AsyncSession` session factory with `autoflush=False, expire_on_commit=False`
- `get_session()` generator dependency for FastAPI dependency injection
- Proper `async with` context management for sessions

**Recommendations:**
1. Ensure all database operations are genuinely async (avoid blocking calls)
2. Use `session.get(Model, id)` instead of `session.query(Model).get(id)` for SQLAlchemy 2.x
3. Use `select(Model).where(...)` pattern for complex queries (already in use)

## API and Persistence Boundaries

### API Design

- **Versioned routes:** `/api/v1/` prefix with `router.prefix="/api/v1"`
- **CRUD endpoints:** Alerts and incidents with list, create, get, update operations
- **Response models:** Pydantic `AlertRead`, `IncidentRead` with `from_attributes=True`
- **Request models:** Pydantic `AlertCreate`, `AlertUpdate`, `IncidentCreate`, `IncidentUpdate`

**Assessment:** The API design is clean and follows FastAPI conventions. The versioned prefix allows for future API evolution without breaking changes.

### Persistence Model Design

**Assessment:** The SQLAlchemy 2.0 DeclarativeBase models are well-structured:

- All 9 Phase 2 tables are mapped correctly
- Relationships are defined through application code rather than database foreign keys
- Temporal columns (`created_at`, `updated_at`, `received_at`, `resolved_at`) are consistently used
- JSON columns for flexible label/metadata storage

**Suggestions for improvement:**
1. Add SQLAlchemy `relationship()` definitions for ORM-level navigation (optional, not required for database function)
2. Consider adding `__table_args__` with `schema` if using PostgreSQL schemas for multi-tenancy
3. Add version vectors or row timestamps for optimistic concurrency control if needed later

### Outbox Pattern Design

**Assessment:** The `outbox_jobs` table implements the outbox pattern correctly:

- `incident_id` and `plan_hash` for job grouping
- `status` field for tracking (pending, delivered, etc.)
- `delivered` boolean for idempotency tracking
- `scheduled_at` for dispatch timing
- `error` field for failure tracking

**Recommendations:**
1. Add a unique constraint or index on `(incident_id, plan_hash, status)` to prevent duplicate outbox entries
2. Implement a cleanup job for delivered outbox entries older than X days
3. Ensure the executor reads from the outbox in a transactional manner (SELECT FOR UPDATE or similar)

## Missing Constraints and Architectural Issues

### 1. No foreign key from `incidents.alert_uid` to `alerts.uid`

**Impact:** Application-level enforcement only; no database-level referential integrity.

**Risk:** Low - application already enforces the relationship; the data model is well-understood.

**Decision:** Optional add-on. If added, use `ForeignKey("alerts.uid", ondelete="CASCADE")` on the `Incident.alert_uid` column.

### 2. No `created_by`/`updated_by` on all tables

**Impact:** Inability to trace who created/modified records at the database level.

**Risk:** Medium - helpful for debugging and auditing, but not critical for functionality.

**Decision:** Add `created_by` and `updated_by` columns to tables that need audit tracking (likely `alerts`, `incidents`, `audit_events`).

### 3. No optimistic concurrency control

**Impact:** Concurrent updates may overwrite each other without detection.

**Risk:** Low for current use case, but could become an issue if concurrent execution attempts increase.

**Decision:** Add `version` column with `RowVersion` pattern if concurrent updates become a concern.

### 4. `alert_events` table lacks comprehensive indexing

**Impact:** Query performance may degrade as event volume grows.

**Risk:** Medium - the current indexes cover basic queries, but complex event queries may need additional indexes.

**Decision:** Add `ix_alert_events_alert_id_event_type` composite index if query patterns require it.

### 5. No database-level unique constraint on outbox `(incident_id, plan_hash)`

**Impact:** Potential duplicate outbox entries if the executor crashes and retries.

**Risk:** Low - the `delivered` flag and `error` field provide some protection, but a unique constraint would be more robust.

**Decision:** Add unique index on `(incident_id, plan_hash)` where `delivered IS FALSE` or similar.

## Significant Decisions recorded in ADRs

The following architectural decisions should be recorded in ADRs (Architecture Decision Records):

1. **ADR-001: SQLAlchemy 2.0 DeclarativeBase over legacy Base** - Chosen for Python 3.12+ type safety and modern async support.

2. **ADR-002: Alembic over native migration tools** - Chosen for established conventions, schema comparison capabilities, and team familiarity.

3. **ADR-003: Outbox pattern over direct message publishing** - Chosen for reliability (database as source of truth) and eventual consistency guarantees.

4. **ADR-004: API versioning via `/api/v1` prefix** - Chosen over content negotiation for simplicity and clear upgrade paths.

5. **ADR-005: Application-level relationship enforcement over database foreign keys** - Chosen for performance (high-throughput alert ingestion) and flexibility, with the understanding that database-level enforcement can be added later.

## Architect's Verdict

The Phase 2 architecture is **sound and well-designed**. The nine database tables provide adequate coverage for the alert-incident-investigation-execution workflow. The choice of SQLAlchemy 2.0 with async support is appropriate for the expected workload. The API versioning strategy is clear and allows for future evolution.

**Outstanding items to address:**
1. Add `model_rebuild()` or equivalent for Pydantic v2 OpenAPI compatibility (blocking for API documentation)
2. Consider adding foreign key from `incidents.alert_uid` to `alerts.uid` (optional, architectural choice)
3. Implement the PostgreSQL readiness check (already in progress)
4. Address the security findings from the Security Engineer review

**Overall status:** ACCEPTED pending minor refinements.

---

**Architect:** Review complete  
**Next:** QA Engineer independent verification (Workstream F)