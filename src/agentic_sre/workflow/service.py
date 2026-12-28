"""Workflow orchestration service shared by the API, demo and tests.

The service is the single place where persistence, policy evaluation, approval,
controlled execution, independent recovery verification and audit trail updates are
coordinated. It never executes a Kubernetes mutation without a verified, unexpired,
single-use approval bound to the exact immutable plan hash.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agentic_sre.audit import (
    AuditChainResult,
    append_audit_event,
    verify_audit_chain,
)
from agentic_sre.core.config import Settings
from agentic_sre.core.metrics import (
    METRIC_AGENT_EXECUTIONS,
    METRIC_APPROVALS,
    METRIC_AUDIT_CHAIN,
    METRIC_EXECUTIONS,
    METRIC_POLICY_EVALUATIONS,
    METRIC_RECOVERY,
    get_metrics_registry,
)
from agentic_sre.core.redaction import (
    REDACTED,
    is_sensitive_key,
    redact_structure,
    redact_text,
)
from agentic_sre.execution.executor import ExecutablePlan, RemediationExecutor
from agentic_sre.execution.k8s import (
    KubernetesActionError,
    KubernetesGateway,
    KubernetesUnavailableError,
)
from agentic_sre.llm.investigation import EvidenceInput, InvestigationService
from agentic_sre.llm.providers import LLMProvider
from agentic_sre.persistence.db import Database
from agentic_sre.persistence.models import (
    Alert,
    Approval,
    AuditEvent,
    Evidence,
    Execution,
    ExecutionAttempt,
    Incident,
    Investigation,
)
from agentic_sre.persistence.models import PolicyDecision as PolicyDecisionModel
from agentic_sre.persistence.models import RecoveryVerification as RecoveryVerificationModel
from agentic_sre.persistence.models import RemediationPlan as RemediationPlanModel
from agentic_sre.policy import (
    SCENARIOS,
    ActionType,
    DecisionOutcome,
    EvidenceSnapshot,
    PolicyEngine,
    PolicyInput,
    build_plan,
    compute_plan_hash,
    plan_hash_payload,
)
from agentic_sre.recovery.verifier import (
    RecoveryVerifier,
    VerificationTarget,
)

logger = structlog.get_logger(__name__)


class ServiceError(Exception):
    """Base class for workflow errors that map to HTTP responses."""

    status_code = 400
    code = "service_error"

    def __init__(
        self, message: str, *, code: str | None = None, status_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(ServiceError):
    """Requested entity does not exist."""

    status_code = 404
    code = "not_found"


class ConflictError(ServiceError):
    """Request conflicts with current state (expiry, replay, tampering)."""

    status_code = 409
    code = "conflict"


class ForbiddenError(ServiceError):
    """Actor is not permitted to perform the requested transition."""

    status_code = 403
    code = "forbidden"


class ValidationError(ServiceError):
    """Input failed validation."""

    status_code = 422
    code = "validation_error"


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _utc(value).isoformat()


@dataclass(frozen=True)
class AlertPayload:
    """Normalized incoming alert payload."""

    summary: str
    description: str | None = None
    uid: str | None = None
    source: str = "alertmanager"
    status: str = "firing"
    severity: str = "warning"
    labels: dict[str, str] = field(default_factory=dict)


_SCENARIO_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("crashloopbackoff", ("crashloop", "crash loop", "crashloopbackoff")),
    ("pending_resource", ("pending", "insufficient resource", "unschedulable")),
    ("failed_rollout", ("rollout", "progress deadline")),
    ("high_utilization", ("high cpu", "high memory", "utilization", "cpu throttle")),
    ("node_not_ready", ("notready", "node not ready", "node down")),
    ("pvc_capacity", ("pvc", "persistentvolume", "disk pressure", "volume capacity")),
    ("service_availability", ("service unavailable", "endpoints", "availability")),
)


def infer_scenario(summary: str, labels: dict[str, str]) -> str | None:
    """Infer a known scenario from explicit labels or alert text."""

    explicit = (labels.get("scenario") or "").strip().lower()[:128]
    if explicit:
        return explicit
    haystack = " ".join([summary.lower(), " ".join(str(v).lower() for v in labels.values())])
    for scenario, needles in _SCENARIO_HINTS:
        if any(needle in haystack for needle in needles):
            return scenario
    return None


_DNS_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


class RemediationService:
    """Coordinates the full alert-to-verification remediation lifecycle."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        gateway: KubernetesGateway,
        provider: LLMProvider,
        *,
        executor: RemediationExecutor | None = None,
        verifier: RecoveryVerifier | None = None,
        policy_engine: PolicyEngine | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.gateway = gateway
        self.provider = provider
        self.investigation = InvestigationService(provider)
        self.executor = executor or RemediationExecutor(
            gateway,
            allowed_namespaces=settings.namespace_list,
            timeout_seconds=settings.execution_timeout_seconds,
            max_retries=settings.execution_max_retries,
        )
        self.verifier = verifier or RecoveryVerifier(gateway)
        self.policy_engine = policy_engine or PolicyEngine()

    # ── serialization helpers ───────────────────────────────────────────

    def _audit(
        self,
        session: Session,
        *,
        event_type: str,
        entity_type: str,
        entity_id: str | int,
        actor: str,
        action: str,
        outcome: str = "success",
        details: dict[str, Any] | None = None,
    ) -> None:
        append_audit_event(
            session,
            event_type=event_type,
            entity_type=entity_type,
            entity_id=entity_id,
            actor=actor,
            action=action,
            outcome=outcome,
            details=redact_structure(details) if details else None,
        )

    def _audit_failure(
        self,
        *,
        event_type: str,
        entity_type: str,
        entity_id: str | int,
        actor: str,
        action: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        # Audit failures must never hide the primary error being propagated, but
        # they are logged so a dropped failure record is not silent.
        try:
            with self.db.session() as session:
                self._audit(
                    session,
                    event_type=event_type,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    actor=actor,
                    action=action,
                    outcome="failure",
                    details=details,
                )
        except Exception as exc:  # pragma: no cover - defensive audit path
            logger.warning(
                "audit.failure_record_dropped",
                event_type=event_type,
                entity_type=entity_type,
                entity_id=str(entity_id),
                error_type=type(exc).__name__,
            )

    @staticmethod
    def serialize_alert(row: Alert) -> dict[str, Any]:
        return {
            "id": row.id,
            "uid": row.uid,
            "source": row.source,
            "status": row.status,
            "severity": row.severity,
            "summary": row.summary,
            "description": row.description,
            "labels": row.labels or {},
            "received_at": _iso(row.received_at),
            "resolved_at": _iso(row.resolved_at),
        }

    @staticmethod
    def serialize_incident(row: Incident) -> dict[str, Any]:
        return {
            "id": row.id,
            "incident_uid": row.incident_uid,
            "alert_uid": row.alert_uid,
            "title": row.title,
            "description": row.description,
            "severity": row.severity,
            "status": row.status,
            "scenario": row.scenario,
            "namespace": row.namespace,
            "target_name": row.target_name,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
            "resolved_at": _iso(row.resolved_at),
        }

    @staticmethod
    def serialize_evidence(row: Evidence) -> dict[str, Any]:
        return {
            "id": row.id,
            "evidence_uid": row.evidence_uid,
            "incident_id": row.incident_id,
            "source": row.source,
            "kind": row.kind,
            "resource_id": row.resource_id,
            "title": row.title,
            "summary": row.summary,
            "data": row.data or {},
            "collected_by": row.collected_by,
            "collected_at": _iso(row.collected_at),
        }

    @staticmethod
    def serialize_investigation(row: Investigation) -> dict[str, Any]:
        return {
            "id": row.id,
            "incident_id": row.incident_id,
            "investigator": row.investigator,
            "status": row.status,
            "provider": row.provider,
            "model_name": row.model_name,
            "prompt_version": row.prompt_version,
            "baseline_hypothesis": row.baseline_hypothesis,
            "hypothesis": row.hypothesis,
            "findings": row.findings,
            "observations": row.observations or [],
            "evidence_ids": row.evidence_ids or [],
            "cited_evidence_ids": row.cited_evidence_ids or [],
            "confidence": row.confidence,
            "success": row.success,
            "error_type": row.error_type,
            "output_serialized": row.output_serialized,
            "latency_seconds": row.latency_seconds,
            "prompt_injection_detected": row.prompt_injection_detected,
            "created_at": _iso(row.created_at),
        }

    @staticmethod
    def serialize_policy_decision(row: PolicyDecisionModel) -> dict[str, Any]:
        return {
            "id": row.id,
            "decision_id": row.decision_id,
            "incident_id": row.incident_id,
            "investigation_id": row.investigation_id,
            "scenario": row.scenario,
            "risk_level": row.risk_level,
            "outcome": row.outcome,
            "requires_approval": row.requires_approval,
            "allowlisted_actions": row.allowlisted_actions or [],
            "reasoning": row.reasoning,
            "policy_version": row.policy_version,
            "evidence_hash": row.evidence_hash,
            "created_at": _iso(row.created_at),
        }

    @staticmethod
    def serialize_plan(row: RemediationPlanModel) -> dict[str, Any]:
        return {
            "id": row.id,
            "plan_id": row.plan_id,
            "decision_id": row.decision_id,
            "incident_id": row.incident_id,
            "action": row.action,
            "namespace": row.namespace,
            "target_name": row.target_name,
            "target_uid": row.target_uid,
            "parameters": row.parameters or {},
            "risk_level": row.risk_level,
            "policy_version": row.policy_version,
            "evidence_ids": row.evidence_ids or [],
            "expected_outcome": row.expected_outcome,
            "rollback_note": row.rollback_note,
            "plan_hash": row.plan_hash,
            "status": row.status,
            "created_at": _iso(row.created_at),
            "expires_at": _iso(row.expires_at),
        }

    @staticmethod
    def serialize_approval(row: Approval) -> dict[str, Any]:
        return {
            "id": row.id,
            "approval_id": row.approval_id,
            "plan_id": row.plan_id,
            "decision_id": row.decision_id,
            "plan_hash": row.plan_hash,
            "incident_id": row.incident_id,
            "requested_by": row.requested_by,
            "status": row.status,
            "approver": row.approver,
            "approved_at": _iso(row.approved_at),
            "comment": row.comment,
            "expires_at": _iso(row.expires_at),
            "consumed_at": _iso(row.consumed_at),
            "created_at": _iso(row.created_at),
        }

    @staticmethod
    def serialize_execution(row: Execution) -> dict[str, Any]:
        return {
            "id": row.id,
            "execution_id": row.execution_id,
            "plan_id": row.plan_id,
            "plan_hash": row.plan_hash,
            "approval_id": row.approval_id,
            "incident_id": row.incident_id,
            "action": row.action,
            "idempotency_key": row.idempotency_key,
            "requested_by": row.requested_by,
            "status": row.status,
            "started_at": _iso(row.started_at),
            "completed_at": _iso(row.completed_at),
            "duration_ms": row.duration_ms,
            "error": row.error,
            "result": row.result or {},
            "created_at": _iso(row.created_at),
        }

    @staticmethod
    def serialize_attempt(row: ExecutionAttempt) -> dict[str, Any]:
        return {
            "id": row.id,
            "execution_id": row.execution_id,
            "attempt_number": row.attempt_number,
            "status": row.status,
            "started_at": _iso(row.started_at),
            "completed_at": _iso(row.completed_at),
            "duration_ms": row.duration_ms,
            "error": row.error,
            "output": row.output,
        }

    @staticmethod
    def serialize_verification(row: RecoveryVerificationModel) -> dict[str, Any]:
        return {
            "id": row.id,
            "verification_id": row.verification_id,
            "incident_id": row.incident_id,
            "plan_id": row.plan_id,
            "execution_id": row.execution_id,
            "overall_status": row.overall_status,
            "checks": row.checks or [],
            "verifier": row.verifier,
            "notes": row.notes,
            "verified_at": _iso(row.verified_at),
        }

    @staticmethod
    def serialize_audit(row: AuditEvent) -> dict[str, Any]:
        return {
            "id": row.id,
            "event_type": row.event_type,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "actor": row.actor,
            "action": row.action,
            "outcome": row.outcome,
            "details": row.details or {},
            "prev_hash": row.prev_hash,
            "event_hash": row.event_hash,
            "created_at": _iso(row.created_at),
        }

    # ── workflow operations ─────────────────────────────────────────────

    def ingest_alert(self, payload: AlertPayload, *, actor: str) -> dict[str, Any]:
        """Persist an alert and create one incident idempotently per alert uid."""

        if not payload.summary.strip():
            raise ValidationError("alert summary is required")
        uid = payload.uid or f"alert-{uuid.uuid4().hex[:12]}"
        with self.db.session() as session:
            existing_alert = session.execute(
                select(Alert).where(Alert.uid == uid)
            ).scalar_one_or_none()
            if existing_alert is not None:
                existing_incident = (
                    session.execute(
                        select(Incident)
                        .where(Incident.alert_uid == uid)
                        .order_by(Incident.id.asc())
                    )
                    .scalars()
                    .first()
                )
                get_metrics_registry().increment(
                    METRIC_AGENT_EXECUTIONS,
                    "Agent executions",
                    {"agent": "alert_ingestion", "outcome": "duplicate"},
                )
                if existing_incident is not None:
                    return {
                        "alert": self.serialize_alert(existing_alert),
                        "incident": self.serialize_incident(existing_incident),
                        "duplicate": True,
                    }

            labels: dict[str, str] = {}
            for raw_key, raw_value in (payload.labels or {}).items():
                key = str(raw_key)
                labels[key] = REDACTED if is_sensitive_key(key) else redact_text(str(raw_value))
            safe_summary = redact_text(payload.summary[:2000])
            safe_description = redact_text((payload.description or "")[:4000]) or None
            alert = Alert(
                uid=uid,
                source=payload.source,
                status=payload.status,
                severity=payload.severity,
                summary=safe_summary,
                description=safe_description,
                labels=labels,
            )
            session.add(alert)
            session.flush()

            scenario = infer_scenario(payload.summary, labels)
            namespace = labels.get("namespace") or (
                self.settings.namespace_list[0] if self.settings.namespace_list else None
            )
            target_name = (
                labels.get("target") or labels.get("deployment") or labels.get("target_name")
            )
            incident = Incident(
                incident_uid=f"inc-{uuid.uuid4().hex[:12]}",
                alert_uid=uid,
                title=safe_summary[:256],
                description=safe_description,
                severity=payload.severity,
                status="open",
                scenario=scenario,
                namespace=namespace,
                target_name=target_name,
            )
            session.add(incident)
            session.flush()
            self._audit(
                session,
                event_type="alert.ingested",
                entity_type="incident",
                entity_id=incident.incident_uid,
                actor=actor,
                action="ingest_alert",
                details={"alert_uid": uid, "severity": payload.severity, "scenario": scenario},
            )
            get_metrics_registry().increment(
                METRIC_AGENT_EXECUTIONS,
                "Agent executions",
                {"agent": "alert_ingestion", "outcome": "created"},
            )
            return {
                "alert": self.serialize_alert(alert),
                "incident": self.serialize_incident(incident),
                "duplicate": False,
            }

    def _incident_or_404(self, session: Session, incident_id: int) -> Incident:
        incident = session.get(Incident, incident_id)
        if incident is None:
            raise NotFoundError(f"incident {incident_id} was not found")
        return incident

    def collect_evidence(self, incident_id: int, *, actor: str) -> list[dict[str, Any]]:
        """Collect fresh Kubernetes and alert evidence for an incident."""

        with self.db.session() as session:
            incident = self._incident_or_404(session, incident_id)
            now = datetime.now(UTC)
            items: list[dict[str, Any]] = []
            alert = session.execute(
                select(Alert).where(Alert.uid == incident.alert_uid)
            ).scalar_one_or_none()
            alert_data: dict[str, Any] = {
                "severity": incident.severity,
                "alert_uid": incident.alert_uid,
                "labels": (alert.labels if alert else {}) or {},
            }
            items.append(
                {
                    "source": "alert",
                    "kind": "alert_metadata",
                    "resource_id": incident.target_name,
                    "title": redact_text(f"Alert metadata for {incident.title}")[:256],
                    "summary": redact_text(
                        f"Alert '{incident.title}' severity={incident.severity} "
                        f"scenario={incident.scenario}"
                    )[:2000],
                    "data": redact_structure(alert_data),
                }
            )
            namespace = incident.namespace
            target = incident.target_name
            namespace_allowed = bool(namespace) and namespace in self.settings.namespace_list
            if namespace and target and not namespace_allowed:
                items.append(
                    {
                        "source": "kubernetes",
                        "kind": "namespace_scope_denied",
                        "resource_id": f"{namespace}/{target}",
                        "title": "Namespace outside allowlisted scope",
                        "summary": (
                            "Alert namespace is not in AGENTIC_SRE_ALLOWED_NAMESPACES; "
                            "cluster evidence collection skipped"
                        ),
                        "data": {"allowed_namespaces": list(self.settings.namespace_list)},
                    }
                )
            if namespace and target and namespace_allowed:
                try:
                    deployment = self.gateway.get_deployment(namespace, target)
                except KubernetesUnavailableError as exc:
                    items.append(
                        {
                            "source": "kubernetes",
                            "kind": "kubernetes_api_status",
                            "resource_id": f"{namespace}/{target}",
                            "title": "Kubernetes API unavailable",
                            "summary": redact_text(f"Unable to read deployment: {exc}")[:2000],
                            "data": {"available": False, "error": type(exc).__name__},
                        }
                    )
                except KubernetesActionError as exc:
                    items.append(
                        {
                            "source": "kubernetes",
                            "kind": "deployment_lookup",
                            "resource_id": f"{namespace}/{target}",
                            "title": "Deployment lookup failed",
                            "summary": redact_text(
                                f"Deployment {namespace}/{target} not readable: {exc}"
                            )[:2000],
                            "data": {"found": False, "error": str(exc)[:500]},
                        }
                    )
                else:
                    meta = deployment.get("metadata", {}) or {}
                    spec = deployment.get("spec", {}) or {}
                    status = deployment.get("status", {}) or {}
                    containers_spec = ((spec.get("template") or {}).get("spec") or {}).get(
                        "containers"
                    ) or []
                    containers = []
                    for container in containers_spec:
                        if not isinstance(container, dict):
                            continue
                        resources = container.get("resources", {}) or {}
                        containers.append(
                            {
                                "name": container.get("name"),
                                "image": container.get("image"),
                                "resources": resources,
                            }
                        )
                    items.append(
                        {
                            "source": "kubernetes",
                            "kind": "deployment",
                            "resource_id": f"{namespace}/{target}",
                            "title": f"Deployment {namespace}/{target} state",
                            "summary": (
                                f"replicas={spec.get('replicas')} "
                                f"ready={status.get('readyReplicas', 0)} "
                                f"available={status.get('availableReplicas', 0)} "
                                f"updated={status.get('updatedReplicas', 0)}"
                            ),
                            "data": redact_structure(
                                {
                                    "uid": meta.get("uid"),
                                    "generation": meta.get("generation"),
                                    "observedGeneration": status.get("observedGeneration"),
                                    "replicas": spec.get("replicas"),
                                    "readyReplicas": status.get("readyReplicas", 0),
                                    "availableReplicas": status.get("availableReplicas", 0),
                                    "updatedReplicas": status.get("updatedReplicas", 0),
                                    "containers": containers,
                                    "images": [c.get("image") for c in containers],
                                    "found": True,
                                }
                            ),
                        }
                    )
                    label_selector = ",".join(
                        f"{k}={v}"
                        for k, v in sorted(
                            (((spec.get("selector") or {}).get("matchLabels")) or {}).items()
                        )
                    )
                    try:
                        pods = self.gateway.list_pods(namespace, label_selector)
                    except (KubernetesUnavailableError, KubernetesActionError) as exc:
                        pods = []
                        items.append(
                            {
                                "source": "kubernetes",
                                "kind": "pods_unavailable",
                                "resource_id": f"{namespace}/{target}",
                                "title": "Pod list unavailable",
                                "summary": redact_text(str(exc))[:2000],
                                "data": {"available": False},
                            }
                        )
                    if pods:
                        pod_summaries: list[dict[str, Any]] = []
                        total_restarts = 0
                        waiting_reasons: list[str] = []
                        for pod in pods:
                            pod_meta = pod.get("metadata", {}) or {}
                            pod_status = pod.get("status", {}) or {}
                            restarts = 0
                            for cs in pod_status.get("containerStatuses", []) or []:
                                restarts += int(cs.get("restartCount", 0) or 0)
                                waiting = ((cs.get("state") or {}).get("waiting") or {}).get(
                                    "reason"
                                )
                                if waiting:
                                    waiting_reasons.append(str(waiting))
                                last_terminated = (
                                    (cs.get("lastState") or {}).get("terminated") or {}
                                ).get("reason")
                                if last_terminated:
                                    waiting_reasons.append(str(last_terminated))
                            total_restarts += restarts
                            pod_summaries.append(
                                {
                                    "name": pod_meta.get("name"),
                                    "phase": pod_status.get("phase"),
                                    "restarts": restarts,
                                }
                            )
                        items.append(
                            {
                                "source": "kubernetes",
                                "kind": "pods",
                                "resource_id": f"{namespace}/{target}",
                                "title": f"Pods for {namespace}/{target}",
                                "summary": (
                                    f"{len(pods)} pod(s), total restarts={total_restarts}, "
                                    f"waiting/termination reasons={sorted(set(waiting_reasons))}"
                                ),
                                "data": redact_structure(
                                    {
                                        "podCount": len(pods),
                                        "totalRestarts": total_restarts,
                                        "reasons": sorted(set(waiting_reasons)),
                                        "pods": pod_summaries,
                                    }
                                ),
                            }
                        )
                try:
                    pvcs = self.gateway.list_pvcs(namespace)
                except (KubernetesUnavailableError, KubernetesActionError):
                    pvcs = []
                if pvcs:
                    pvc_summaries = [
                        {
                            "name": (pvc.get("metadata", {}) or {}).get("name"),
                            "phase": (pvc.get("status", {}) or {}).get("phase"),
                        }
                        for pvc in pvcs
                    ]
                    items.append(
                        {
                            "source": "kubernetes",
                            "kind": "persistent_volume_claims",
                            "resource_id": namespace,
                            "title": f"PersistentVolumeClaims in {namespace}",
                            "summary": f"{len(pvcs)} PVC(s): "
                            + ", ".join(
                                f"{p['name']}={p['phase']}" for p in pvc_summaries if p.get("name")
                            ),
                            "data": {"pvcs": pvc_summaries},
                        }
                    )

            created: list[dict[str, Any]] = []
            for item in items:
                row = Evidence(
                    evidence_uid=f"ev-{uuid.uuid4().hex[:12]}",
                    incident_id=incident.id,
                    source=item["source"],
                    kind=item["kind"],
                    resource_id=item.get("resource_id"),
                    title=item.get("title"),
                    summary=item.get("summary"),
                    data=item.get("data") or {},
                    collected_by=actor,
                    collected_at=now,
                )
                session.add(row)
                session.flush()
                created.append(self.serialize_evidence(row))
            incident.updated_at = now
            self._audit(
                session,
                event_type="evidence.collected",
                entity_type="incident",
                entity_id=incident.incident_uid,
                actor=actor,
                action="collect_evidence",
                details={"evidence_count": len(created), "kinds": [c["kind"] for c in created]},
            )
            return created

    def investigate(self, incident_id: int, *, actor: str) -> dict[str, Any]:
        """Run the investigation agent over persisted evidence and persist the result."""

        with self.db.session() as session:
            incident = self._incident_or_404(session, incident_id)
            evidence_rows = (
                session.execute(
                    select(Evidence)
                    .where(Evidence.incident_id == incident_id)
                    .order_by(Evidence.id.asc())
                )
                .scalars()
                .all()
            )
            evidence_inputs = [
                EvidenceInput(
                    evidence_uid=row.evidence_uid,
                    source=row.source,
                    kind=row.kind,
                    title=row.title or "",
                    summary=row.summary or "",
                    data=row.data or {},
                    collected_at=row.collected_at,
                )
                for row in evidence_rows
            ]
            outcome = self.investigation.investigate(
                incident.scenario,
                evidence_inputs,
                investigator=actor,
            )
            status = "completed"
            row = Investigation(
                incident_id=incident.id,
                investigator=actor,
                status=status,
                provider=outcome.provider,
                model_name=outcome.model,
                prompt_version=outcome.prompt_version,
                baseline_hypothesis=outcome.baseline_hypothesis,
                hypothesis=outcome.hypothesis,
                findings=outcome.output_serialized,
                observations=outcome.observations,
                evidence_ids=[item.evidence_uid for item in evidence_inputs],
                cited_evidence_ids=outcome.cited_evidence_ids,
                confidence=outcome.confidence,
                success=outcome.success,
                error_type=outcome.error_type,
                output_serialized=outcome.output_serialized,
                latency_seconds=outcome.latency_seconds,
                prompt_injection_detected=outcome.prompt_injection_detected,
                created_at=datetime.now(UTC),
            )
            session.add(row)
            session.flush()
            incident.updated_at = datetime.now(UTC)
            self._audit(
                session,
                event_type="investigation.completed",
                entity_type="incident",
                entity_id=incident.incident_uid,
                actor=actor,
                action="investigate",
                outcome="success" if outcome.success else "fallback",
                details={
                    "investigation_id": row.id,
                    "provider": outcome.provider,
                    "success": outcome.success,
                    "error_type": outcome.error_type,
                    "confidence": outcome.confidence,
                    "prompt_injection_detected": outcome.prompt_injection_detected,
                },
            )
            get_metrics_registry().increment(
                METRIC_AGENT_EXECUTIONS,
                "Agent executions",
                {"agent": "investigation", "outcome": "success" if outcome.success else "fallback"},
            )
            return self.serialize_investigation(row)

    def _derive_parameters(
        self,
        scenario: str,
        evidence_rows: list[Evidence],
        supplied: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if supplied is not None:
            return dict(supplied)
        definition = SCENARIOS.get(scenario)
        if definition is None or definition.primary_action is None:
            return {}
        action = definition.primary_action
        if action in (ActionType.RESTART_DEPLOYMENT, ActionType.ROLLBACK_DEPLOYMENT):
            return {}
        if action is ActionType.UPDATE_RESOURCE_LIMITS:
            container_name = "app"
            for row in evidence_rows:
                if row.kind == "deployment" and isinstance(row.data, dict):
                    containers = row.data.get("containers") or []
                    for container in containers:
                        if isinstance(container, dict) and isinstance(container.get("name"), str):
                            candidate = container["name"]
                            if _DNS_LABEL.fullmatch(candidate):
                                container_name = candidate
                                break
                    break
            params: dict[str, Any] = {
                "container": container_name,
                "memory_limit": "256Mi",
                "cpu_limit": "500m",
            }
            if scenario == "pending_resource":
                params["memory_request"] = "64Mi"
                params["cpu_request"] = "50m"
            return params
        defaults: dict[ActionType, dict[str, Any]] = {
            ActionType.SCALE_DEPLOYMENT: {"replicas": 2},
        }
        return dict(defaults.get(action, {}))

    def evaluate_policy(
        self,
        incident_id: int,
        *,
        actor: str,
        parameters: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Evaluate deterministic policy and create an immutable plan when permitted."""

        with self.db.session() as session:
            incident = self._incident_or_404(session, incident_id)
            evidence_rows = (
                session.execute(
                    select(Evidence)
                    .where(Evidence.incident_id == incident_id)
                    .order_by(Evidence.id.asc())
                )
                .scalars()
                .all()
            )
            investigation = (
                session.execute(
                    select(Investigation)
                    .where(Investigation.incident_id == incident_id)
                    .order_by(Investigation.id.desc())
                    .limit(1)
                )
                .scalars()
                .first()
            )
            snapshots = tuple(
                EvidenceSnapshot(
                    evidence_uid=row.evidence_uid,
                    source=row.source,
                    kind=row.kind,
                    title=row.title or "",
                    summary=row.summary or "",
                    data=row.data or {},
                    collected_at=_utc(row.collected_at),
                )
                for row in evidence_rows
            )
            current_time = now or datetime.now(UTC)
            scenario = incident.scenario or ""
            derived_parameters = self._derive_parameters(scenario, list(evidence_rows), parameters)
            investigation_status = investigation.status if investigation is not None else "missing"
            policy_input = PolicyInput(
                scenario=incident.scenario,
                incident_id=incident.id,
                investigation_id=investigation.id if investigation is not None else None,
                investigation_status=investigation_status,
                hypothesis=(investigation.hypothesis if investigation is not None else ""),
                evidence=snapshots,
                namespace=incident.namespace,
                target_name=incident.target_name,
                parameters=derived_parameters,
                allowed_namespaces=self.settings.namespace_list,
                now=current_time,
            )
            decision = self.policy_engine.evaluate(policy_input)
            decision_row = PolicyDecisionModel(
                decision_id=decision.decision_id,
                incident_id=incident.id,
                investigation_id=investigation.id if investigation is not None else None,
                scenario=decision.scenario,
                risk_level=decision.risk_level.value,
                outcome=decision.outcome.value,
                requires_approval=decision.requires_approval,
                allowlisted_actions=[action.value for action in decision.allowlisted_actions],
                reasoning=decision.reasoning,
                policy_version=decision.policy_version,
                evidence_hash=decision.evidence_hash,
                created_at=current_time,
            )
            session.add(decision_row)
            session.flush()
            get_metrics_registry().increment(
                METRIC_POLICY_EVALUATIONS,
                "Policy evaluations",
                {"scenario": decision.scenario, "outcome": decision.outcome.value},
            )
            plan_dict: dict[str, Any] | None = None
            if decision.outcome is not DecisionOutcome.DENY:
                definition = SCENARIOS.get(decision.scenario)
                if definition is None or definition.primary_action is None:
                    raise RuntimeError("policy decision referenced an unknown scenario")
                target_uid: str | None = None
                for row in evidence_rows:
                    if row.kind == "deployment" and isinstance(row.data, dict):
                        uid_value = row.data.get("uid")
                        if isinstance(uid_value, str):
                            target_uid = uid_value
                        break
                plan = build_plan(
                    decision,
                    incident_id=incident.id,
                    namespace=incident.namespace or "",
                    target_name=incident.target_name or "",
                    target_uid=target_uid,
                    parameters=derived_parameters,
                    evidence_ids=[row.evidence_uid for row in evidence_rows],
                    ttl_seconds=self.settings.plan_ttl_seconds,
                    now=current_time,
                )
                plan_row = RemediationPlanModel(
                    plan_id=plan.plan_id,
                    decision_id=decision.decision_id,
                    incident_id=incident.id,
                    action=plan.action.value,
                    namespace=plan.namespace,
                    target_name=plan.target_name,
                    target_uid=plan.target_uid,
                    parameters=plan.parameters,
                    risk_level=plan.risk_level.value,
                    policy_version=plan.policy_version,
                    evidence_ids=list(plan.evidence_ids),
                    expected_outcome=plan.expected_outcome,
                    rollback_note=plan.rollback_note,
                    plan_hash=plan.plan_hash,
                    status="proposed",
                    created_at=current_time,
                    expires_at=plan.expires_at,
                )
                session.add(plan_row)
                session.flush()
                plan_dict = self.serialize_plan(plan_row)
                incident.status = "awaiting_approval" if decision.requires_approval else "planned"
                self._audit(
                    session,
                    event_type="plan.created",
                    entity_type="plan",
                    entity_id=plan.plan_id,
                    actor=actor,
                    action="create_remediation_plan",
                    details={
                        "incident_id": incident.id,
                        "action": plan.action.value,
                        "plan_hash": plan.plan_hash,
                    },
                )
            else:
                incident.status = "denied" if decision.scenario not in SCENARIOS else "escalated"
            incident.updated_at = current_time
            self._audit(
                session,
                event_type="policy.evaluated",
                entity_type="incident",
                entity_id=incident.incident_uid,
                actor=actor,
                action="evaluate_policy",
                outcome=decision.outcome.value,
                details={
                    "decision_id": decision.decision_id,
                    "scenario": decision.scenario,
                    "outcome": decision.outcome.value,
                    "risk_level": decision.risk_level.value,
                    "reasoning": decision.reasoning,
                    "preconditions": decision.preconditions,
                },
            )
            return {
                "decision": self.serialize_policy_decision(decision_row),
                "plan": plan_dict,
            }

    def request_approval(
        self,
        plan_id: str,
        *,
        actor: str,
        ttl_seconds: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Create a pending approval request for an immutable plan."""

        with self.db.session() as session:
            plan = session.execute(
                select(RemediationPlanModel).where(RemediationPlanModel.plan_id == plan_id)
            ).scalar_one_or_none()
            if plan is None:
                raise NotFoundError(f"plan {plan_id} was not found")
            current_time = now or datetime.now(UTC)
            if not self._verify_plan_row(plan):
                raise ConflictError(
                    "stored plan hash does not match plan content",
                    code="plan_tampered",
                )
            if _utc(plan.expires_at) <= current_time:
                raise ConflictError("plan has expired", code="plan_expired")
            if plan.status not in {"proposed", "approval_rejected"}:
                raise ConflictError(
                    f"plan in status '{plan.status}' cannot request approval",
                    code="invalid_plan_state",
                )
            effective_ttl = (
                ttl_seconds if ttl_seconds is not None else self.settings.approval_ttl_seconds
            )
            if effective_ttl <= 0:
                raise ValidationError("ttl_seconds must be positive")
            expires_at = current_time + timedelta(seconds=effective_ttl)
            approval = Approval(
                approval_id=f"apr-{uuid.uuid4().hex[:12]}",
                plan_id=plan.plan_id,
                decision_id=plan.decision_id,
                plan_hash=plan.plan_hash,
                incident_id=plan.incident_id,
                requested_by=actor,
                status="pending",
                expires_at=expires_at,
                created_at=current_time,
            )
            session.add(approval)
            plan.status = "awaiting_approval"
            session.flush()
            get_metrics_registry().increment(
                METRIC_APPROVALS,
                "Approval decisions",
                {"outcome": "requested"},
            )
            self._audit(
                session,
                event_type="approval.requested",
                entity_type="approval",
                entity_id=approval.approval_id,
                actor=actor,
                action="request_approval",
                details={
                    "plan_id": plan.plan_id,
                    "plan_hash": plan.plan_hash,
                    "expires_at": _iso(expires_at),
                },
            )
            return self.serialize_approval(approval)

    def _verify_plan_row(self, plan: RemediationPlanModel) -> bool:
        payload = plan_hash_payload(
            plan_id=plan.plan_id,
            decision_id=plan.decision_id,
            incident_id=plan.incident_id,
            action=plan.action,
            namespace=plan.namespace,
            target_name=plan.target_name,
            target_uid=plan.target_uid,
            parameters=plan.parameters or {},
            risk_level=plan.risk_level,
            policy_version=plan.policy_version,
            evidence_ids=list(plan.evidence_ids or []),
            expected_outcome=plan.expected_outcome,
            rollback_note=plan.rollback_note,
            expires_at=_utc(plan.expires_at),
        )
        return compute_plan_hash(payload) == plan.plan_hash

    def decide_approval(
        self,
        approval_id: str,
        *,
        actor: str,
        approve: bool,
        comment: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Approve or reject a pending approval; enforces separation of duties and expiry."""

        with self.db.session() as session:
            approval = session.execute(
                select(Approval).where(Approval.approval_id == approval_id)
            ).scalar_one_or_none()
            if approval is None:
                raise NotFoundError(f"approval {approval_id} was not found")
            current_time = now or datetime.now(UTC)
            if approval.status != "pending":
                raise ConflictError(
                    f"approval is already '{approval.status}'",
                    code="approval_not_pending",
                )
            if actor == approval.requested_by:
                self._audit(
                    session,
                    event_type="approval.decided",
                    entity_type="approval",
                    entity_id=approval.approval_id,
                    actor=actor,
                    action="approve" if approve else "reject",
                    outcome="denied",
                    details={"reason": "self_approval_forbidden"},
                )
                session.commit()
                raise ForbiddenError(
                    "requester cannot approve their own remediation plan",
                    code="self_approval_forbidden",
                )
            if _utc(approval.expires_at) <= current_time:
                approval.status = "expired"
                self._audit(
                    session,
                    event_type="approval.expired",
                    entity_type="approval",
                    entity_id=approval.approval_id,
                    actor=actor,
                    action="approval_expiry_check",
                    outcome="failure",
                    details={"expires_at": _iso(approval.expires_at)},
                )
                session.commit()
                get_metrics_registry().increment(
                    METRIC_APPROVALS, "Approval decisions", {"outcome": "expired"}
                )
                raise ConflictError("approval has expired", code="approval_expired")
            plan = session.execute(
                select(RemediationPlanModel).where(RemediationPlanModel.plan_id == approval.plan_id)
            ).scalar_one_or_none()
            if plan is None:
                raise NotFoundError(f"plan {approval.plan_id} was not found")
            if plan.plan_hash != approval.plan_hash or not self._verify_plan_row(plan):
                approval.status = "rejected"
                self._audit(
                    session,
                    event_type="approval.decided",
                    entity_type="approval",
                    entity_id=approval.approval_id,
                    actor=actor,
                    action="approve" if approve else "reject",
                    outcome="failure",
                    details={"reason": "plan_hash_mismatch"},
                )
                session.commit()
                raise ConflictError(
                    "approval plan hash does not match the current plan",
                    code="approval_plan_mismatch",
                )
            if plan.status != "awaiting_approval":
                raise ConflictError(
                    f"plan is in status '{plan.status}' and is not awaiting a decision",
                    code="plan_not_awaiting_approval",
                )
            approval.status = "approved" if approve else "rejected"
            approval.approver = actor
            approval.approved_at = current_time
            approval.comment = (comment or "")[:2000] or None
            plan.status = "approved" if approve else "approval_rejected"
            outcome = "approved" if approve else "rejected"
            get_metrics_registry().increment(
                METRIC_APPROVALS, "Approval decisions", {"outcome": outcome}
            )
            self._audit(
                session,
                event_type="approval.decided",
                entity_type="approval",
                entity_id=approval.approval_id,
                actor=actor,
                action="approve" if approve else "reject",
                outcome=outcome,
                details={
                    "plan_id": plan.plan_id,
                    "plan_hash": plan.plan_hash,
                    "comment": approval.comment,
                },
            )
            return self.serialize_approval(approval)

    def execute_plan(
        self,
        plan_id: str,
        approval_id: str,
        *,
        actor: str,
        idempotency_key: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Validate approval/hash/expiry/idempotency then execute the allowlisted action.

        The approval claim and in-flight execution row are committed *before* the
        Kubernetes mutation. That makes duplicate or concurrent execution requests
        lose at the database boundary rather than after a second mutation, and a
        crash or database failure after mutation cannot leave the approval reusable.
        """

        current_time = now or datetime.now(UTC)
        derived_key = idempotency_key or f"{approval_id}:{plan_id}"
        execution_id = f"exec-{uuid.uuid4().hex[:12]}"
        exec_plan: ExecutablePlan

        with self.db.session() as session:
            plan = session.execute(
                select(RemediationPlanModel).where(RemediationPlanModel.plan_id == plan_id)
            ).scalar_one_or_none()
            if plan is None:
                raise NotFoundError(f"plan {plan_id} was not found")
            approval = session.execute(
                select(Approval).where(Approval.approval_id == approval_id)
            ).scalar_one_or_none()
            if approval is None:
                raise NotFoundError(f"approval {approval_id} was not found")

            def reject(code: str, message: str, status_code: int = 409) -> NoReturn:
                self._audit(
                    session,
                    event_type="execution.rejected",
                    entity_type="plan",
                    entity_id=plan_id,
                    actor=actor,
                    action="execute_plan",
                    outcome="denied",
                    details={"approval_id": approval_id, "reason": code},
                )
                session.commit()
                raise ServiceError(message, code=code, status_code=status_code)

            if approval.plan_id != plan.plan_id:
                reject("approval_plan_mismatch", "approval belongs to a different plan")
            if not self._verify_plan_row(plan):
                reject(
                    "plan_tampered",
                    "plan hash verification failed: plan content has been modified",
                )
            if _utc(plan.expires_at) <= current_time:
                reject("plan_expired", "plan has expired", status_code=409)
            if approval.status != "approved":
                reject(
                    "approval_not_approved",
                    f"approval is '{approval.status}', not approved",
                    status_code=403,
                )
            if approval.plan_hash != plan.plan_hash:
                reject(
                    "approval_plan_mismatch",
                    "approval hash does not match the plan hash",
                )
            if _utc(approval.expires_at) <= current_time:
                reject("approval_expired", "approval has expired")
            if approval.consumed_at is not None:
                reject(
                    "approval_already_used",
                    "approval has already been consumed by a previous execution",
                )
            if plan.status != "approved":
                reject(
                    "plan_not_executable",
                    f"plan status is '{plan.status}', not executable",
                )
            existing = session.execute(
                select(Execution).where(Execution.idempotency_key == derived_key)
            ).scalar_one_or_none()
            if existing is not None:
                reject(
                    "duplicate_execution",
                    f"duplicate execution detected for idempotency key '{derived_key}'",
                )

            try:
                action = ActionType(plan.action)
            except ValueError:
                reject(
                    "action_not_allowlisted",
                    f"action '{plan.action}' is not allowlisted",
                    403,
                )

            # Atomic single-use claim: only the transaction that flips consumed_at
            # from NULL wins; concurrent requests observe rowcount 0 and stop here.
            claim_time = datetime.now(UTC)
            claim = session.execute(
                update(Approval)
                .where(
                    Approval.approval_id == approval.approval_id,
                    Approval.status == "approved",
                    Approval.consumed_at.is_(None),
                )
                .values(consumed_at=claim_time)
            )
            if getattr(claim, "rowcount", 0) != 1:
                reject(
                    "approval_already_used",
                    "approval has already been consumed by a concurrent execution",
                )
            approval.consumed_at = claim_time

            execution = Execution(
                execution_id=execution_id,
                plan_id=plan.plan_id,
                plan_hash=plan.plan_hash,
                approval_id=approval.approval_id,
                incident_id=plan.incident_id,
                action=plan.action,
                idempotency_key=derived_key,
                requested_by=actor,
                status="running",
                started_at=current_time,
                completed_at=None,
                duration_ms=0.0,
                error=None,
                result=None,
                created_at=current_time,
            )
            session.add(execution)
            plan.status = "executing"
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                raise ConflictError(
                    "duplicate execution detected", code="duplicate_execution"
                ) from None
            self._audit(
                session,
                event_type="execution.started",
                entity_type="execution",
                entity_id=execution_id,
                actor=actor,
                action=plan.action,
                details={
                    "plan_id": plan.plan_id,
                    "approval_id": approval.approval_id,
                    "idempotency_key": derived_key,
                },
            )
            exec_plan = ExecutablePlan(
                plan_id=plan.plan_id,
                plan_hash=plan.plan_hash,
                action=action,
                namespace=plan.namespace,
                target_name=plan.target_name,
                target_uid=plan.target_uid,
                parameters=dict(plan.parameters or {}),
            )

        # The claim above is durable; the Kubernetes mutation happens here.
        execution_result = self.executor.execute(exec_plan)
        status = execution_result.status

        with self.db.session() as session:
            execution_row = session.execute(
                select(Execution).where(Execution.execution_id == execution_id)
            ).scalar_one_or_none()
            if execution_row is None:  # pragma: no cover - defensive invariant
                raise RuntimeError(f"execution {execution_id} disappeared after claim")
            plan = session.execute(
                select(RemediationPlanModel).where(RemediationPlanModel.plan_id == plan_id)
            ).scalar_one()
            approval = session.execute(
                select(Approval).where(Approval.approval_id == approval_id)
            ).scalar_one()

            execution_row.status = status
            execution_row.started_at = (
                execution_result.attempts[0].started_at
                if execution_result.attempts
                else current_time
            )
            execution_row.completed_at = datetime.now(UTC)
            execution_row.duration_ms = execution_result.duration_ms
            execution_row.error = (
                redact_text(execution_result.error) if execution_result.error else None
            )
            execution_row.result = execution_result.output
            for attempt in execution_result.attempts:
                session.add(
                    ExecutionAttempt(
                        execution_id=execution_id,
                        attempt_number=attempt.attempt_number,
                        status=attempt.status,
                        started_at=attempt.started_at,
                        completed_at=attempt.completed_at,
                        duration_ms=attempt.duration_ms,
                        error=redact_text(attempt.error) if attempt.error else None,
                        output=(
                            redact_text(str(attempt.output)) if attempt.output is not None else None
                        ),
                    )
                )
            plan.status = "executed" if status == "succeeded" else f"execution_{status}"
            incident = session.get(Incident, plan.incident_id)
            if incident is not None:
                incident.status = "executed" if status == "succeeded" else "execution_failed"
                incident.updated_at = datetime.now(UTC)
            get_metrics_registry().increment(
                METRIC_EXECUTIONS,
                "Remediation executions",
                {"action": plan.action, "status": status},
            )
            self._audit(
                session,
                event_type="execution.completed",
                entity_type="execution",
                entity_id=execution_id,
                actor=actor,
                action=plan.action,
                outcome="success" if status == "succeeded" else "failure",
                details={
                    "plan_id": plan.plan_id,
                    "approval_id": approval.approval_id,
                    "status": status,
                    "attempts": len(execution_result.attempts),
                    "error": execution_result.error,
                    "idempotency_key": derived_key,
                },
            )
            session.flush()
            attempts_rows = (
                session.execute(
                    select(ExecutionAttempt)
                    .where(ExecutionAttempt.execution_id == execution_id)
                    .order_by(ExecutionAttempt.attempt_number.asc())
                )
                .scalars()
                .all()
            )
            return {
                "execution": self.serialize_execution(execution_row),
                "attempts": [self.serialize_attempt(attempt) for attempt in attempts_rows],
            }

    def verify_recovery(
        self,
        incident_id: int,
        *,
        plan_id: str,
        execution_id: str | None,
        actor: str,
    ) -> dict[str, Any]:
        """Run independent recovery verification and persist the linked result."""

        with self.db.session() as session:
            incident = self._incident_or_404(session, incident_id)
            plan = session.execute(
                select(RemediationPlanModel).where(
                    RemediationPlanModel.plan_id == plan_id,
                    RemediationPlanModel.incident_id == incident_id,
                )
            ).scalar_one_or_none()
            if plan is None:
                raise NotFoundError(f"plan {plan_id} was not found for incident {incident_id}")
            if execution_id is None:
                raise ValidationError("execution_id is required for recovery verification")
            if execution_id is not None:
                execution = session.execute(
                    select(Execution).where(
                        Execution.execution_id == execution_id,
                        Execution.plan_id == plan_id,
                    )
                ).scalar_one_or_none()
                if execution is None:
                    raise NotFoundError(
                        f"execution {execution_id} was not found for plan {plan_id}"
                    )
            target = VerificationTarget(
                namespace=plan.namespace,
                target_name=plan.target_name,
                action=plan.action,
                parameters=dict(plan.parameters or {}),
            )
            outcome = self.verifier.verify(target)
            now = datetime.now(UTC)
            verification = RecoveryVerificationModel(
                verification_id=f"ver-{uuid.uuid4().hex[:12]}",
                incident_id=incident_id,
                plan_id=plan_id,
                execution_id=execution_id,
                overall_status=outcome.overall_status.value,
                checks=[check.to_dict() for check in outcome.checks],
                verifier=self.verifier.verifier_name,
                notes=outcome.notes,
                verified_at=now,
            )
            session.add(verification)
            session.flush()
            status_value = outcome.overall_status.value
            incident.status = {
                "recovered": "resolved",
                "partially_recovered": "partially_recovered",
                "not_recovered": "not_recovered",
                "verification_failed": "verification_failed",
            }.get(status_value, status_value)
            if status_value == "recovered":
                incident.resolved_at = now
            else:
                incident.resolved_at = None
            incident.updated_at = now
            get_metrics_registry().increment(
                METRIC_RECOVERY,
                "Recovery verifications",
                {"status": status_value},
            )
            self._audit(
                session,
                event_type="recovery.verified",
                entity_type="incident",
                entity_id=incident.incident_uid,
                actor=actor,
                action="verify_recovery",
                outcome="success" if status_value == "recovered" else "failure",
                details={
                    "verification_id": verification.verification_id,
                    "plan_id": plan_id,
                    "execution_id": execution_id,
                    "overall_status": status_value,
                    "checks": [
                        check.to_dict()["check_name"] + ":" + check.to_dict()["status"]
                        for check in outcome.checks
                    ],
                },
            )
            return self.serialize_verification(verification)

    # ── read helpers ────────────────────────────────────────────────────

    def list_alerts(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.execute(select(Alert).order_by(Alert.id.desc())).scalars().all()
            return [self.serialize_alert(row) for row in rows]

    def list_incidents(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.execute(select(Incident).order_by(Incident.id.desc())).scalars().all()
            return [self.serialize_incident(row) for row in rows]

    def get_incident(self, incident_id: int) -> dict[str, Any]:
        with self.db.session() as session:
            incident = self._incident_or_404(session, incident_id)
            return self.serialize_incident(incident)

    def list_evidence(self, incident_id: int) -> list[dict[str, Any]]:
        with self.db.session() as session:
            self._incident_or_404(session, incident_id)
            rows = (
                session.execute(
                    select(Evidence)
                    .where(Evidence.incident_id == incident_id)
                    .order_by(Evidence.id.asc())
                )
                .scalars()
                .all()
            )
            return [self.serialize_evidence(row) for row in rows]

    def list_investigations(self, incident_id: int) -> list[dict[str, Any]]:
        with self.db.session() as session:
            self._incident_or_404(session, incident_id)
            rows = (
                session.execute(
                    select(Investigation)
                    .where(Investigation.incident_id == incident_id)
                    .order_by(Investigation.id.asc())
                )
                .scalars()
                .all()
            )
            return [self.serialize_investigation(row) for row in rows]

    def list_policy_decisions(self, incident_id: int) -> list[dict[str, Any]]:
        with self.db.session() as session:
            self._incident_or_404(session, incident_id)
            rows = (
                session.execute(
                    select(PolicyDecisionModel)
                    .where(PolicyDecisionModel.incident_id == incident_id)
                    .order_by(PolicyDecisionModel.id.asc())
                )
                .scalars()
                .all()
            )
            return [self.serialize_policy_decision(row) for row in rows]

    def list_plans(self, incident_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            statement = select(RemediationPlanModel).order_by(RemediationPlanModel.id.desc())
            if incident_id is not None:
                self._incident_or_404(session, incident_id)
                statement = statement.where(RemediationPlanModel.incident_id == incident_id)
            rows = session.execute(statement).scalars().all()
            return [self.serialize_plan(row) for row in rows]

    def get_plan(self, plan_id: str) -> dict[str, Any]:
        with self.db.session() as session:
            row = session.execute(
                select(RemediationPlanModel).where(RemediationPlanModel.plan_id == plan_id)
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"plan {plan_id} was not found")
            return self.serialize_plan(row)

    def list_approvals(self, incident_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            statement = select(Approval).order_by(Approval.id.desc())
            if incident_id is not None:
                statement = statement.where(Approval.incident_id == incident_id)
            rows = session.execute(statement).scalars().all()
            return [self.serialize_approval(row) for row in rows]

    def get_approval(self, approval_id: str) -> dict[str, Any]:
        with self.db.session() as session:
            row = session.execute(
                select(Approval).where(Approval.approval_id == approval_id)
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"approval {approval_id} was not found")
            return self.serialize_approval(row)

    def list_executions(self, incident_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            statement = select(Execution).order_by(Execution.id.desc())
            if incident_id is not None:
                statement = statement.where(Execution.incident_id == incident_id)
            rows = session.execute(statement).scalars().all()
            results: list[dict[str, Any]] = []
            for row in rows:
                attempts = (
                    session.execute(
                        select(ExecutionAttempt)
                        .where(ExecutionAttempt.execution_id == row.execution_id)
                        .order_by(ExecutionAttempt.attempt_number.asc())
                    )
                    .scalars()
                    .all()
                )
                results.append(
                    {
                        **self.serialize_execution(row),
                        "attempts": [self.serialize_attempt(a) for a in attempts],
                    }
                )
            return results

    def get_execution(self, execution_id: str) -> dict[str, Any]:
        with self.db.session() as session:
            row = session.execute(
                select(Execution).where(Execution.execution_id == execution_id)
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"execution {execution_id} was not found")
            attempts = (
                session.execute(
                    select(ExecutionAttempt)
                    .where(ExecutionAttempt.execution_id == execution_id)
                    .order_by(ExecutionAttempt.attempt_number.asc())
                )
                .scalars()
                .all()
            )
            return {
                **self.serialize_execution(row),
                "attempts": [self.serialize_attempt(a) for a in attempts],
            }

    def list_verifications(self, incident_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            statement = select(RecoveryVerificationModel).order_by(
                RecoveryVerificationModel.id.desc()
            )
            if incident_id is not None:
                statement = statement.where(RecoveryVerificationModel.incident_id == incident_id)
            rows = session.execute(statement).scalars().all()
            return [self.serialize_verification(row) for row in rows]

    def list_audit(
        self,
        *,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.db.session() as session:
            statement = select(AuditEvent).order_by(AuditEvent.id.asc())
            if entity_type:
                statement = statement.where(AuditEvent.entity_type == entity_type)
            if entity_id:
                statement = statement.where(AuditEvent.entity_id == entity_id)
            rows = session.execute(statement).scalars().all()
            bounded = max(1, limit)
            return [self.serialize_audit(row) for row in rows[-bounded:]]

    def verify_audit(self) -> dict[str, Any]:
        with self.db.session() as session:
            result: AuditChainResult = verify_audit_chain(session)
            get_metrics_registry().set_gauge(
                METRIC_AUDIT_CHAIN,
                1.0 if result.valid else 0.0,
                "Audit hash chain validity (1=valid, 0=invalid)",
            )
            return {
                "valid": result.valid,
                "event_count": result.event_count,
                "first_invalid_id": result.first_invalid_id,
                "reason": result.reason,
            }

    def dashboard_overview(self) -> dict[str, Any]:
        """Return persisted operational totals and recent incident summaries."""

        with self.db.session() as session:
            incident_statuses = dict(
                session.execute(
                    select(Incident.status, func.count(Incident.id)).group_by(Incident.status)
                ).all()
            )
            totals = {
                "alerts": session.execute(select(func.count(Alert.id))).scalar_one(),
                "incidents": session.execute(select(func.count(Incident.id))).scalar_one(),
                "evidence": session.execute(select(func.count(Evidence.id))).scalar_one(),
                "investigations": session.execute(
                    select(func.count(Investigation.id))
                ).scalar_one(),
                "policy_decisions": session.execute(
                    select(func.count(PolicyDecisionModel.id))
                ).scalar_one(),
                "plans": session.execute(select(func.count(RemediationPlanModel.id))).scalar_one(),
                "approvals": session.execute(select(func.count(Approval.id))).scalar_one(),
                "executions": session.execute(select(func.count(Execution.id))).scalar_one(),
                "recovery_verifications": session.execute(
                    select(func.count(RecoveryVerificationModel.id))
                ).scalar_one(),
                "audit_events": session.execute(select(func.count(AuditEvent.id))).scalar_one(),
            }
            execution_statuses = dict(
                session.execute(
                    select(Execution.status, func.count(Execution.id)).group_by(Execution.status)
                ).all()
            )
            verification_statuses = dict(
                session.execute(
                    select(
                        RecoveryVerificationModel.overall_status,
                        func.count(RecoveryVerificationModel.id),
                    ).group_by(RecoveryVerificationModel.overall_status)
                ).all()
            )
            chain = verify_audit_chain(session)
            recent_rows = (
                session.execute(select(Incident).order_by(Incident.id.desc()).limit(25))
                .scalars()
                .all()
            )
            recent: list[dict[str, Any]] = []
            for incident in recent_rows:
                latest_investigation = (
                    session.execute(
                        select(Investigation)
                        .where(Investigation.incident_id == incident.id)
                        .order_by(Investigation.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                latest_decision = (
                    session.execute(
                        select(PolicyDecisionModel)
                        .where(PolicyDecisionModel.incident_id == incident.id)
                        .order_by(PolicyDecisionModel.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                latest_plan = (
                    session.execute(
                        select(RemediationPlanModel)
                        .where(RemediationPlanModel.incident_id == incident.id)
                        .order_by(RemediationPlanModel.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                latest_approval = (
                    session.execute(
                        select(Approval)
                        .where(Approval.incident_id == incident.id)
                        .order_by(Approval.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                latest_execution = (
                    session.execute(
                        select(Execution)
                        .where(Execution.incident_id == incident.id)
                        .order_by(Execution.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                latest_verification = (
                    session.execute(
                        select(RecoveryVerificationModel)
                        .where(RecoveryVerificationModel.incident_id == incident.id)
                        .order_by(RecoveryVerificationModel.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                recent.append(
                    {
                        **self.serialize_incident(incident),
                        "investigation": (
                            self.serialize_investigation(latest_investigation)
                            if latest_investigation
                            else None
                        ),
                        "policy_decision": (
                            self.serialize_policy_decision(latest_decision)
                            if latest_decision
                            else None
                        ),
                        "plan": self.serialize_plan(latest_plan) if latest_plan else None,
                        "approval": (
                            self.serialize_approval(latest_approval) if latest_approval else None
                        ),
                        "execution": (
                            self.serialize_execution(latest_execution) if latest_execution else None
                        ),
                        "recovery_verification": (
                            self.serialize_verification(latest_verification)
                            if latest_verification
                            else None
                        ),
                    }
                )
            return {
                "totals": totals,
                "incident_statuses": incident_statuses,
                "execution_statuses": execution_statuses,
                "verification_statuses": verification_statuses,
                "audit_chain": {
                    "valid": chain.valid,
                    "event_count": chain.event_count,
                    "first_invalid_id": chain.first_invalid_id,
                    "reason": chain.reason,
                },
                "recent_incidents": recent,
            }
