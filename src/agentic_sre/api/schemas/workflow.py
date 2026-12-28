"""Request schemas for the versioned workflow API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AlertCreate(BaseModel):
    """Inbound alert payload."""

    model_config = ConfigDict(extra="forbid")

    uid: str | None = Field(default=None, max_length=128)
    source: str = Field(default="alertmanager", max_length=64)
    status: str = Field(default="firing", max_length=32)
    severity: str = Field(default="warning", max_length=16)
    summary: str = Field(min_length=3, max_length=2000)
    description: str | None = Field(default=None, max_length=4000)
    labels: dict[str, str] = Field(default_factory=dict)


class PolicyEvaluationCreate(BaseModel):
    """Optional parameter overrides for policy evaluation/plan generation."""

    model_config = ConfigDict(extra="forbid")

    parameters: dict[str, Any] | None = None


class ApprovalCreate(BaseModel):
    """Request a new approval for a remediation plan."""

    model_config = ConfigDict(extra="forbid")

    ttl_seconds: int | None = Field(default=None, ge=1, le=86400)


class ApprovalDecisionCreate(BaseModel):
    """Approve or reject a pending approval."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=2000)


class ExecutionCreate(BaseModel):
    """Execute an approved, hash-bound remediation plan."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str = Field(min_length=3, max_length=96)
    approval_id: str = Field(min_length=3, max_length=96)
    idempotency_key: str | None = Field(default=None, max_length=128)


class RecoveryVerificationCreate(BaseModel):
    """Run independent recovery verification for a plan/execution."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str = Field(min_length=3, max_length=96)
    execution_id: str | None = Field(default=None, max_length=96)
