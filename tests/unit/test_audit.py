from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from agentic_sre.audit import (
    GENESIS_HASH,
    append_audit_event,
    compute_event_hash,
    verify_audit_chain,
)
from agentic_sre.persistence.db import Database
from agentic_sre.persistence.models import AuditEvent


def _db() -> Database:
    db = Database("sqlite:///:memory:")
    db.create_all()
    return db


def test_audit_chain_appends_linked_events_and_verifies() -> None:
    db = _db()
    with db.session() as session:
        first = append_audit_event(
            session,
            event_type="alert",
            entity_type="alert",
            entity_id=1,
            actor="operator",
            action="ingest",
            details={"summary": "crashloop", "token": "supersecret"},
        )
        second = append_audit_event(
            session,
            event_type="policy",
            entity_type="decision",
            entity_id="dec-1",
            actor="operator",
            action="evaluate",
            outcome="allowed",
        )
        assert first.prev_hash == GENESIS_HASH
        assert second.prev_hash == first.event_hash
        assert first.event_hash != second.event_hash
        # Secret redaction is applied before hashing and persistence.
        assert first.details["token"] == "[REDACTED]"  # noqa: S105
        result = verify_audit_chain(session)
    assert result.valid is True
    assert result.event_count == 2
    assert result.first_invalid_id is None
    assert result.reason is None
    db.dispose()


def test_audit_chain_detects_modified_event_content() -> None:
    db = _db()
    with db.session() as session:
        append_audit_event(
            session,
            event_type="alert",
            entity_type="alert",
            entity_id=1,
            actor="operator",
            action="ingest",
        )
        append_audit_event(
            session,
            event_type="approval",
            entity_type="approval",
            entity_id="apr-1",
            actor="approver",
            action="approve",
        )
    with db.session() as session:
        row = session.execute(select(AuditEvent).where(AuditEvent.action == "approve")).scalar_one()
        row.action = "tampered"
    with db.session() as session:
        result = verify_audit_chain(session)
    assert result.valid is False
    assert result.first_invalid_id == 2
    assert "event_hash does not match" in (result.reason or "")
    db.dispose()


def test_audit_chain_detects_deleted_event_breaks_linkage() -> None:
    db = _db()
    with db.session() as session:
        append_audit_event(
            session, event_type="a", entity_type="x", entity_id=1, actor="u", action="a1"
        )
        append_audit_event(
            session, event_type="b", entity_type="x", entity_id=2, actor="u", action="a2"
        )
        append_audit_event(
            session, event_type="c", entity_type="x", entity_id=3, actor="u", action="a3"
        )
    with db.session() as session:
        middle = session.execute(select(AuditEvent).where(AuditEvent.action == "a2")).scalar_one()
        session.delete(middle)
    with db.session() as session:
        result = verify_audit_chain(session)
    assert result.valid is False
    assert result.first_invalid_id == 3
    assert "prev_hash" in (result.reason or "")
    db.dispose()


def test_empty_audit_chain_is_valid() -> None:
    db = _db()
    with db.session() as session:
        result = verify_audit_chain(session)
    assert result.valid is True
    assert result.event_count == 0
    db.dispose()


def test_event_hash_is_deterministic_and_covers_all_fields() -> None:
    ts = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    kwargs = {
        "prev_hash": GENESIS_HASH,
        "event_type": "alert",
        "entity_type": "alert",
        "entity_id": "1",
        "actor": "operator",
        "action": "ingest",
        "outcome": "success",
        "details": {"a": 1},
        "created_at": ts,
    }
    base = compute_event_hash(**kwargs)
    assert len(base) == 64
    assert compute_event_hash(**kwargs) == base
    for field_name, value in (
        ("prev_hash", "1" * 64),
        ("event_type", "other"),
        ("entity_type", "incident"),
        ("entity_id", "2"),
        ("actor", "admin"),
        ("action", "approve"),
        ("outcome", "failure"),
        ("details", {"a": 2}),
        ("created_at", datetime(2026, 1, 2, 3, 4, 6, tzinfo=UTC)),
    ):
        changed = dict(kwargs)
        changed[field_name] = value
        assert compute_event_hash(**changed) != base
