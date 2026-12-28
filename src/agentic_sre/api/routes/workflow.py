"""Versioned workflow API: alerts, incidents, evidence, investigation, policy,
approvals, controlled execution, recovery verification, audit and dashboard views.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from agentic_sre.api.auth import require_roles
from agentic_sre.api.schemas.workflow import (
    AlertCreate,
    ApprovalCreate,
    ApprovalDecisionCreate,
    ExecutionCreate,
    PolicyEvaluationCreate,
    RecoveryVerificationCreate,
)
from agentic_sre.core.security import Identity
from agentic_sre.workflow.service import AlertPayload, RemediationService

router = APIRouter(prefix="/api/v1", tags=["workflow"])

READ_ROLES = ("viewer", "operator", "approver", "admin")
OPERATE_ROLES = ("operator", "admin")
APPROVE_ROLES = ("approver", "admin")
READ_DEPENDENCY = Depends(require_roles(*READ_ROLES))
OPERATE_DEPENDENCY = Depends(require_roles(*OPERATE_ROLES))
APPROVE_DEPENDENCY = Depends(require_roles(*APPROVE_ROLES))


def _service(request: Request) -> RemediationService:
    service = getattr(request.app.state, "service", None)
    if not isinstance(service, RemediationService):
        raise RuntimeError("Workflow service is not configured")
    return service


# ── alerts & incidents ─────────────────────────────────────────────────


@router.post("/alerts", status_code=status.HTTP_201_CREATED, summary="Ingest alert")
def ingest_alert(
    payload: AlertCreate,
    request: Request,
    identity: Identity = OPERATE_DEPENDENCY,
) -> dict[str, object]:
    service = _service(request)
    result = service.ingest_alert(
        AlertPayload(
            uid=payload.uid,
            source=payload.source,
            status=payload.status,
            severity=payload.severity,
            summary=payload.summary,
            description=payload.description,
            labels=payload.labels,
        ),
        actor=identity.username,
    )
    return dict(result)


@router.get("/alerts", summary="List alerts")
def list_alerts(
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_alerts()}


@router.get("/incidents", summary="List incidents")
def list_incidents(
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_incidents()}


@router.get("/incidents/{incident_id}", summary="Get incident")
def get_incident(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return _service(request).get_incident(incident_id)


@router.get("/incidents/{incident_id}/evidence", summary="List incident evidence")
def list_evidence(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_evidence(incident_id)}


@router.post(
    "/incidents/{incident_id}/evidence",
    status_code=status.HTTP_201_CREATED,
    summary="Collect fresh incident evidence",
)
def collect_evidence(
    incident_id: int,
    request: Request,
    identity: Identity = OPERATE_DEPENDENCY,
) -> dict[str, object]:
    return {"items": _service(request).collect_evidence(incident_id, actor=identity.username)}


@router.get("/incidents/{incident_id}/investigations", summary="List incident investigations")
def list_investigations(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_investigations(incident_id)}


@router.post(
    "/incidents/{incident_id}/investigate",
    status_code=status.HTTP_201_CREATED,
    summary="Run investigation agent",
)
def investigate(
    incident_id: int,
    request: Request,
    identity: Identity = OPERATE_DEPENDENCY,
) -> dict[str, object]:
    return _service(request).investigate(incident_id, actor=identity.username)


@router.get("/incidents/{incident_id}/policy-decisions", summary="List policy decisions")
def list_policy_decisions(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_policy_decisions(incident_id)}


@router.post(
    "/incidents/{incident_id}/evaluate-policy",
    status_code=status.HTTP_201_CREATED,
    summary="Evaluate policy and propose remediation plan",
)
def evaluate_policy(
    incident_id: int,
    request: Request,
    payload: PolicyEvaluationCreate | None = None,
    identity: Identity = OPERATE_DEPENDENCY,
) -> dict[str, object]:
    parameters = payload.parameters if payload is not None else None
    return _service(request).evaluate_policy(
        incident_id, actor=identity.username, parameters=parameters
    )


@router.get("/incidents/{incident_id}/plans", summary="List plans for incident")
def list_incident_plans(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_plans(incident_id)}


@router.get("/incidents/{incident_id}/executions", summary="List executions for incident")
def list_incident_executions(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_executions(incident_id)}


@router.get(
    "/incidents/{incident_id}/recovery-verifications",
    summary="List recovery verifications for incident",
)
def list_incident_verifications(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_verifications(incident_id)}


@router.post(
    "/incidents/{incident_id}/verify-recovery",
    status_code=status.HTTP_201_CREATED,
    summary="Run independent recovery verification",
)
def verify_recovery(
    incident_id: int,
    payload: RecoveryVerificationCreate,
    request: Request,
    identity: Identity = OPERATE_DEPENDENCY,
) -> dict[str, object]:
    return _service(request).verify_recovery(
        incident_id,
        plan_id=payload.plan_id,
        execution_id=payload.execution_id,
        actor=identity.username,
    )


# ── plans, approvals, executions ───────────────────────────────────────


@router.get("/plans", summary="List remediation plans")
def list_plans(
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_plans()}


@router.get("/plans/{plan_id}", summary="Get remediation plan")
def get_plan(
    plan_id: str,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return _service(request).get_plan(plan_id)


@router.post(
    "/plans/{plan_id}/approval-requests",
    status_code=status.HTTP_201_CREATED,
    summary="Request approval for a plan",
)
def request_approval(
    plan_id: str,
    request: Request,
    payload: ApprovalCreate | None = None,
    identity: Identity = OPERATE_DEPENDENCY,
) -> dict[str, object]:
    ttl = payload.ttl_seconds if payload is not None else None
    return _service(request).request_approval(plan_id, actor=identity.username, ttl_seconds=ttl)


@router.get("/approvals", summary="List approvals")
def list_approvals(
    request: Request,
    incident_id: int | None = Query(default=None),
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_approvals(incident_id)}


@router.get("/approvals/{approval_id}", summary="Get approval")
def get_approval(
    approval_id: str,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return _service(request).get_approval(approval_id)


@router.post("/approvals/{approval_id}/decision", summary="Approve or reject")
def decide_approval(
    approval_id: str,
    payload: ApprovalDecisionCreate,
    request: Request,
    identity: Identity = APPROVE_DEPENDENCY,
) -> dict[str, object]:
    return _service(request).decide_approval(
        approval_id,
        actor=identity.username,
        approve=payload.decision == "approve",
        comment=payload.comment,
    )


@router.get("/executions", summary="List executions")
def list_executions(
    request: Request,
    incident_id: int | None = Query(default=None),
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_executions(incident_id)}


@router.get("/executions/{execution_id}", summary="Get execution")
def get_execution(
    execution_id: str,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return _service(request).get_execution(execution_id)


@router.post(
    "/executions",
    status_code=status.HTTP_201_CREATED,
    summary="Execute approved remediation plan",
)
def execute_plan(
    payload: ExecutionCreate,
    request: Request,
    identity: Identity = OPERATE_DEPENDENCY,
) -> dict[str, object]:
    return _service(request).execute_plan(
        payload.plan_id,
        payload.approval_id,
        actor=identity.username,
        idempotency_key=payload.idempotency_key,
    )


@router.get("/recovery-verifications", summary="List recovery verifications")
def list_verifications(
    request: Request,
    incident_id: int | None = Query(default=None),
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {"items": _service(request).list_verifications(incident_id)}


# ── audit & dashboard ──────────────────────────────────────────────────


@router.get("/audit", summary="List audit trail")
def list_audit(
    request: Request,
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return {
        "items": _service(request).list_audit(
            entity_type=entity_type, entity_id=entity_id, limit=limit
        )
    }


@router.get("/audit/verify", summary="Verify audit hash chain integrity")
def verify_audit(
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return _service(request).verify_audit()


@router.get("/dashboard/overview", summary="Dashboard operational overview")
def dashboard_overview(
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    return _service(request).dashboard_overview()


@router.get("/dashboard/incidents/{incident_id}", summary="Dashboard incident detail")
def dashboard_incident_detail(
    incident_id: int,
    request: Request,
    identity: Identity = READ_DEPENDENCY,
) -> dict[str, object]:
    del identity
    service = _service(request)
    return {
        "incident": service.get_incident(incident_id),
        "evidence": service.list_evidence(incident_id),
        "investigations": service.list_investigations(incident_id),
        "policy_decisions": service.list_policy_decisions(incident_id),
        "plans": service.list_plans(incident_id),
        "approvals": service.list_approvals(incident_id),
        "executions": service.list_executions(incident_id),
        "recovery_verifications": service.list_verifications(incident_id),
    }
