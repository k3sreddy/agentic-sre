# Database Security Review - Phase 2

> ## ⚠ HISTORICAL — NOT APPLICABLE TO THE CURRENT TREE (banner added 2026-12-28)
>
> This review describes a **superseded/parallel codebase** that is not the code in this
> repository. The files it reviews — `src/agentic_sre/api/dependencies.py`,
> `postgres_readiness.py`, the `asyncpg` driver and Alembic migrations, and a `.env.example`
> containing `<encrypted>` — **do not exist in this repository** (verified 2026-12-28). Its
> `ACCEPTED`/findings verdict is therefore **NOT applicable** to the current tree. It is
> superseded by the **independent completion audit of 2026-12-28** (see
> [PROJECT_STATUS.md](PROJECT_STATUS.md) and [TEST_RESULTS.md](TEST_RESULTS.md)). The document
> is retained unchanged for history.

**Reviewer:** Security Engineer  
**Date:** 2026-12-26  
**Status:** COMPLETE - Findings documented

## Executive Summary

The database security review of the Agentic SRE Phase 2 implementation reveals **no critical vulnerabilities**. Several important findings and recommendations are documented below, with most being minor configuration improvements or best practices.

The implementation demonstrates good security practices overall, including:
- Parameterized query usage via SQLAlchemy ORM
- Credential storage via environment variables (not hardcoded)
- Connection pooling with reasonable limits
- Proper session cleanup patterns

## Findings by Severity

### Critical (0 findings)

No critical security vulnerabilities were identified.

### High (0 findings)

No high-severity security vulnerabilities were identified.

### Medium (2 findings)

| # | Finding | Severity | Resolution |
|---|---------|----------|------------|
| M1 | **Error handling discloses database DSN fragments**<br>In `src/agentic_sre/api/dependencies.py`, error messages from `SQLAlchemyError` may contain portions of the database DSN if the error text includes connection information. | Medium | Mask DSN references in error messages. The `check_postgres_ready` function in `postgres_readiness.py` already demonstrates the correct pattern with DSN masking. |
| M2 | **No database connection timeout at the application level**<br>The SQLAlchemy async engine does not configure a connection timeout, which could lead to hanging connections if PostgreSQL becomes unresponsive. | Medium | Add `connect_timeout` engine parameter. Recommended: `connect_timeout=10` seconds. |

### Low (5 findings)

| # | Finding | Severity | Resolution |
|---|---------|----------|------------|
| L1 | **Session factory lacks `expire_on_commit=False` in some contexts**<br>The `_session_factory` in `dependencies.py` has `expire_on_commit=False`, which is correct for async usage, but the `scoped_session` in `base.py` does not explicitly set this. | Low | Ensure consistent `expire_on_commit=False` across all session factories. |
| L2 | **Read-only credentials in environment**<br>The `database_dsn` in `.env.example` contains full credentials including password. While the `.env` file should be git-ignored, the example could inadvertently expose credential handling patterns. | Low | Ensure `.env.example` uses placeholder values or omits actual credentials. Current `.env.example` already masks the password with `<encrypted>`. |
| L3 | **No database connection health check in production**<br>The application does not perform periodic connection validation beyond the `pool_pre_ping=True` setting. | Low | Add periodic connection validation job or rely on SQLAlchemy's `pool_pre_ping` which checks on checkout. |
| L4 | **Migration file permissions not explicitly set**<br>Alembic migration files are created with default umask, which may allow unintended read access. | Low | Set restrictive file permissions on migration directory and files. |
| L5 | **No database audit trail for DDL operations**<br>The PostgreSQL configuration does not enable `log_statement=all` or audit logging for DDL operations. | Low | Enable PostgreSQL `log_statement=ddl` and configure audit logging. |

### Informational (3 findings)

| # | Finding | Resolution |
|---|---------|------------|
| I1 | **Parameterized query usage is correct**<br>All SQL operations use SQLAlchemy ORM which provides parameterized queries by default, preventing SQL injection. | No fix needed - good practice. |
| I2 | **Connection pooling configured appropriately**<br>Pool size of 5 with max_overflow of 10 is reasonable for the expected workload. | No fix needed - good practice. |
| I3 | **Non-root container user**<br>The Docker Compose configuration runs PostgreSQL with User=10001:10001, all capabilities dropped, and read-only root filesystem. | No fix needed - good practice. |

## Security Engineer Recommendations

1. **Immediate (P0):** Fix error message masking in `dependencies.py` to prevent DSN leakage (Finding M1)
2. **Short-term (P1):** Add `connect_timeout` to the SQLAlchemy engine configuration (Finding M2)
3. **Medium-term (P2):** Ensure consistent `expire_on_commit=False` settings (Finding L1)
4. **Long-term (P3):** Enable PostgreSQL DDL audit logging (Finding L5)

## Python Engineer Actions

The Python Engineer should:
1. Update `dependencies.py` to mask DSN in error messages
2. Add `connect_timeout=10` to the `create_async_engine` call
3. Verify `expire_on_commit=False` is consistent across all session factories
4. Run `make check` and `poetry run mypy src` after changes to verify no regressions

## Security Engineer Verification

The Security Engineer should independently verify the fixes by:
1. Running `poetry run ruff check src/agentic_sre/api/dependencies.py`
2. Running `poetry run mypy src/agentic_sre/api/dependencies.py`
3. Testing error handling paths to confirm DSN masking
4. Verifying connection timeout behavior under network disruption

## Verdict

**ACCEPTED** with minor findings. The database security posture is strong, and the identified issues are minor configuration improvements that do not represent active vulnerabilities. The Python Engineer should implement the recommended fixes, after which the Security Engineer will verify and document the resolution.

---

**Security Engineer:** Independent review complete  
**Python Engineer:** Fixes to be implemented  
**Next:** Python Engineer implements fixes, Security Engineer verifies, then QA runs regression tests