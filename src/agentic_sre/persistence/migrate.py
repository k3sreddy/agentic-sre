"""Lightweight versioned migration runner.

The platform uses SQLAlchemy metadata for cross-dialect DDL and records applied
versions in ``schema_migrations``. PostgreSQL additionally receives an append-only
trigger protecting ``audit_events`` from UPDATE/DELETE.

Usage::

    python -m agentic_sre.persistence.migrate upgrade
    python -m agentic_sre.persistence.migrate status
    python -m agentic_sre.persistence.migrate downgrade
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from contextlib import suppress

from sqlalchemy import text
from sqlalchemy.engine import Connection

from agentic_sre.core.config import Settings
from agentic_sre.persistence.db import Database
from agentic_sre.persistence.models import Base

MIGRATION_VERSIONS: tuple[str, ...] = ("0001_initial", "0002_audit_append_only")

_PG_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION agentic_sre_audit_append_only()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events;
CREATE TRIGGER audit_events_append_only
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION agentic_sre_audit_append_only();
"""

_PG_DROP_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events;
DROP FUNCTION IF EXISTS agentic_sre_audit_append_only();
"""


def _dialect(database: Database) -> str:
    return database.engine.dialect.name


def _applied_versions(connection: Connection) -> set[str]:
    connection.execute(
        text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version VARCHAR(64) PRIMARY KEY, "
            "applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
    )
    rows = connection.execute(text("SELECT version FROM schema_migrations")).all()
    return {str(row[0]) for row in rows}


def _migration_0001_upgrade(database: Database) -> None:
    Base.metadata.create_all(database.engine)


def _migration_0002_upgrade(database: Database) -> None:
    if _dialect(database) != "postgresql":
        return
    with database.engine.begin() as connection:
        connection.execute(text(_PG_TRIGGER_SQL))


def _migration_0002_downgrade(database: Database) -> None:
    if _dialect(database) != "postgresql":
        return
    with database.engine.begin() as connection:
        connection.execute(text(_PG_DROP_TRIGGER_SQL))


_UPGRADES: dict[str, Callable[[Database], None]] = {
    "0001_initial": _migration_0001_upgrade,
    "0002_audit_append_only": _migration_0002_upgrade,
}


def upgrade(database: Database) -> list[str]:
    """Apply all pending migrations and return the versions applied in this run."""

    applied_now: list[str] = []
    with database.engine.begin() as connection:
        applied = _applied_versions(connection)
    for version in MIGRATION_VERSIONS:
        if version in applied:
            continue
        _UPGRADES[version](database)
        with database.engine.begin() as connection:
            connection.execute(
                text("INSERT INTO schema_migrations (version) VALUES (:version)"),
                {"version": version},
            )
        applied_now.append(version)
    return applied_now


def status(database: Database) -> dict[str, object]:
    """Return applied and pending migration versions."""

    with database.engine.begin() as connection:
        applied = _applied_versions(connection)
    return {
        "applied": sorted(applied),
        "pending": [version for version in MIGRATION_VERSIONS if version not in applied],
    }


def downgrade(database: Database) -> None:
    """Drop all platform schema objects (local/test databases only)."""

    if _dialect(database) == "postgresql":
        with suppress(Exception):
            _migration_0002_downgrade(database)
    Base.metadata.drop_all(database.engine)
    with database.engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS schema_migrations"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agentic SRE database migrations")
    parser.add_argument("command", choices=["upgrade", "downgrade", "status"])
    args = parser.parse_args(argv)
    settings = Settings()
    database = Database(settings.database_url)
    try:
        if args.command == "upgrade":
            applied = upgrade(database)
            print(f"applied: {', '.join(applied) if applied else 'none (up to date)'}")
        elif args.command == "downgrade":
            downgrade(database)
            print("downgrade complete")
        else:
            result = status(database)
            print(f"applied: {result['applied']}")
            print(f"pending: {result['pending']}")
    finally:
        database.dispose()
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entrypoint
    sys.exit(main())
