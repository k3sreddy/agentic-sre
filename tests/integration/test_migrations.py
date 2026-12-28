from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from agentic_sre.audit import append_audit_event, verify_audit_chain
from agentic_sre.persistence.db import Database
from agentic_sre.persistence.migrate import (
    MIGRATION_VERSIONS,
    downgrade,
    status,
    upgrade,
)


def test_sqlite_migrations_upgrade_status_and_downgrade(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/migration.db"
    db = Database(url)
    try:
        assert status(db) == {
            "applied": [],
            "pending": list(MIGRATION_VERSIONS),
        }
        applied = upgrade(db)
        assert applied == list(MIGRATION_VERSIONS)
        assert status(db) == {"applied": list(MIGRATION_VERSIONS), "pending": []}
        assert upgrade(db) == []
        tables = set(inspect(db.engine).get_table_names())
        for expected in (
            "alerts",
            "incidents",
            "evidence",
            "investigations",
            "policy_decisions",
            "remediation_plans",
            "approvals",
            "executions",
            "execution_attempts",
            "recovery_verifications",
            "audit_events",
            "schema_migrations",
        ):
            assert expected in tables
        downgrade(db)
        remaining = set(inspect(db.engine).get_table_names())
        assert "alerts" not in remaining
        assert "schema_migrations" not in remaining
        assert upgrade(db) == list(MIGRATION_VERSIONS)
    finally:
        db.dispose()


def test_sqlite_migration_ping_reports_healthy(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{tmp_path}/ping.db")
    try:
        assert db.ping() is True
        upgrade(db)
        assert db.ping() is True
    finally:
        db.dispose()


def test_database_ping_returns_false_when_engine_unusable() -> None:
    db = Database("sqlite:///:memory:")
    db.dispose()
    # A disposed engine can recreate connections for sqlite memory, so simulate a
    # broken engine explicitly.
    db.engine = None  # type: ignore[assignment]
    assert db.ping() is False


POSTGRES_URL = os.environ.get("AGENTIC_SRE_TEST_POSTGRES_URL", "").strip()


@pytest.mark.skipif(not POSTGRES_URL, reason="AGENTIC_SRE_TEST_POSTGRES_URL not configured")
def test_postgres_migrations_and_append_only_audit_trigger() -> None:
    db = Database(POSTGRES_URL)
    try:
        downgrade(db)
        assert status(db) == {"applied": [], "pending": list(MIGRATION_VERSIONS)}
        applied = upgrade(db)
        assert applied == list(MIGRATION_VERSIONS)
        assert status(db) == {"applied": list(MIGRATION_VERSIONS), "pending": []}

        with db.session() as session:
            append_audit_event(
                session,
                event_type="test.event",
                entity_type="test",
                entity_id=1,
                actor="tester",
                action="append",
            )
            assert verify_audit_chain(session).valid is True

        with pytest.raises(SQLAlchemyError), db.engine.begin() as connection:
            connection.execute(text("UPDATE audit_events SET actor = 'attacker'"))
        with pytest.raises(SQLAlchemyError), db.engine.begin() as connection:
            connection.execute(text("DELETE FROM audit_events"))

        with db.session() as session:
            assert verify_audit_chain(session).event_count == 1
    finally:
        try:
            downgrade(db)
        finally:
            db.dispose()
