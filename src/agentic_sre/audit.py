"""Tamper-evident audit trail with a SHA256 hash chain."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from agentic_sre.core.redaction import redact_structure
from agentic_sre.persistence.models import AuditEvent

GENESIS_HASH = "0" * 64
# Stable key for pg_advisory_xact_lock; serializes audit chain appends until commit.
_AUDIT_CHAIN_LOCK_KEY = 0x4147454E


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _normalize_datetime(value: datetime) -> str:
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.replace(tzinfo=None).isoformat(timespec="microseconds")


def compute_event_hash(
    *,
    prev_hash: str,
    event_type: str,
    entity_type: str,
    entity_id: str,
    actor: str,
    action: str,
    outcome: str,
    details: dict[str, Any] | None,
    created_at: datetime,
) -> str:
    """Compute the SHA256 hash for an audit event in the chain."""

    payload = {
        "prev_hash": prev_hash,
        "event_type": event_type,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "actor": actor,
        "action": action,
        "outcome": outcome,
        "details": details or {},
        "created_at": _normalize_datetime(created_at),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def append_audit_event(
    session: Session,
    *,
    event_type: str,
    entity_type: str,
    entity_id: str | int,
    actor: str,
    action: str,
    outcome: str = "success",
    details: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> AuditEvent:
    """Append a hash-chained audit event to the trail.

    The event hash covers the previous hash and all semantic fields, so mutating an
    event or removing events from the middle breaks verification of the chain from
    that point onward. Truncating the tail is only detectable with an external
    anchor (see docs/SECURITY_MODEL.md). On PostgreSQL a transaction-scoped
    advisory lock serializes concurrent chain appends until commit.
    """

    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _AUDIT_CHAIN_LOCK_KEY})
    last = session.execute(
        select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)
    ).scalar_one_or_none()
    prev_hash = last.event_hash if last is not None else GENESIS_HASH
    timestamp = created_at or datetime.now(UTC)
    safe_details = redact_structure(details) if details else {}
    event_hash = compute_event_hash(
        prev_hash=prev_hash,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=str(entity_id),
        actor=actor,
        action=action,
        outcome=outcome,
        details=safe_details,
        created_at=timestamp,
    )
    event = AuditEvent(
        event_type=event_type,
        entity_type=entity_type,
        entity_id=str(entity_id),
        actor=actor,
        action=action,
        outcome=outcome,
        details=safe_details,
        prev_hash=prev_hash,
        event_hash=event_hash,
        created_at=timestamp,
    )
    session.add(event)
    session.flush()
    return event


@dataclass(frozen=True)
class AuditChainResult:
    """Result of verifying the audit hash chain."""

    valid: bool
    event_count: int
    first_invalid_id: int | None = None
    reason: str | None = None


def verify_audit_chain(session: Session) -> AuditChainResult:
    """Verify every audit event hash and linkage in insertion order."""

    events = session.execute(select(AuditEvent).order_by(AuditEvent.id.asc())).scalars().all()
    expected_prev = GENESIS_HASH
    for event in events:
        if event.prev_hash != expected_prev:
            return AuditChainResult(
                valid=False,
                event_count=len(events),
                first_invalid_id=event.id,
                reason="prev_hash does not match previous event hash",
            )
        recomputed = compute_event_hash(
            prev_hash=event.prev_hash,
            event_type=event.event_type,
            entity_type=event.entity_type,
            entity_id=event.entity_id,
            actor=event.actor,
            action=event.action,
            outcome=event.outcome,
            details=event.details,
            created_at=event.created_at,
        )
        if recomputed != event.event_hash:
            return AuditChainResult(
                valid=False,
                event_count=len(events),
                first_invalid_id=event.id,
                reason="event_hash does not match event content",
            )
        expected_prev = event.event_hash
    return AuditChainResult(valid=True, event_count=len(events))
