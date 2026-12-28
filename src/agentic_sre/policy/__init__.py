"""Deterministic policy engine and immutable remediation planning.

The policy engine consumes persisted investigation state and deterministic evidence.
LLM output is never trusted to choose the scenario, risk level, allowed actions, or
parameters; unknown scenarios and failed preconditions default to DENY.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

POLICY_VERSION = "1.0"


class RiskLevel(StrEnum):
    """Risk classification for remediation proposals."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DecisionOutcome(StrEnum):
    """Outcome of policy evaluation."""

    ALLOW = "allow"
    REQUIRES_APPROVAL = "requires_approval"
    DENY = "deny"


class ActionType(StrEnum):
    """Explicitly allowlisted Kubernetes remediation actions."""

    RESTART_DEPLOYMENT = "restart_deployment"
    ROLLBACK_DEPLOYMENT = "rollback_deployment"
    UPDATE_RESOURCE_LIMITS = "update_resource_limits"
    SCALE_DEPLOYMENT = "scale_deployment"


ALLOWLISTED_ACTIONS: frozenset[ActionType] = frozenset(ActionType)

_DNS_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
_MEMORY_PATTERN = re.compile(r"^(\d+)(Mi|Gi)$")
_CPU_PATTERN = re.compile(r"^(\d+)m$")
_CONTAINER_NAME = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")

MEMORY_MIN_MI = 16
MEMORY_MAX_MI = 1024
CPU_MIN_M = 10
CPU_MAX_M = 1000
REPLICAS_MIN = 1
REPLICAS_MAX = 5


@dataclass(frozen=True)
class ScenarioDefinition:
    """Deterministic policy for a known incident scenario."""

    scenario: str
    risk_level: RiskLevel
    outcome: DecisionOutcome
    allowlisted_actions: tuple[ActionType, ...]
    primary_action: ActionType | None
    expected_outcome: str
    rollback_note: str
    reason: str


SCENARIOS: dict[str, ScenarioDefinition] = {
    "crashloopbackoff": ScenarioDefinition(
        scenario="crashloopbackoff",
        risk_level=RiskLevel.MEDIUM,
        outcome=DecisionOutcome.REQUIRES_APPROVAL,
        allowlisted_actions=(ActionType.RESTART_DEPLOYMENT, ActionType.UPDATE_RESOURCE_LIMITS),
        primary_action=ActionType.RESTART_DEPLOYMENT,
        expected_outcome="Deployment rolls out a fresh pod and the workload becomes ready",
        rollback_note="Previous ReplicaSet remains available for rollback",
        reason=(
            "Pod is crash looping; restart or bounded resource limit update permitted with approval"
        ),
    ),
    "pending_resource": ScenarioDefinition(
        scenario="pending_resource",
        risk_level=RiskLevel.MEDIUM,
        outcome=DecisionOutcome.REQUIRES_APPROVAL,
        allowlisted_actions=(ActionType.UPDATE_RESOURCE_LIMITS,),
        primary_action=ActionType.UPDATE_RESOURCE_LIMITS,
        expected_outcome=("Deployment resource requests/limits are adjusted within bounds"),
        rollback_note="Re-apply previous resource limits from the recorded deployment evidence",
        reason=(
            "Pod is pending on resource constraints; bounded resource limit update with approval"
        ),
    ),
    "failed_rollout": ScenarioDefinition(
        scenario="failed_rollout",
        risk_level=RiskLevel.HIGH,
        outcome=DecisionOutcome.REQUIRES_APPROVAL,
        allowlisted_actions=(ActionType.ROLLBACK_DEPLOYMENT, ActionType.RESTART_DEPLOYMENT),
        primary_action=ActionType.ROLLBACK_DEPLOYMENT,
        expected_outcome="Deployment returns to the previous working ReplicaSet template",
        rollback_note="Roll forward again by re-applying the failed template at a later revision",
        reason=(
            "Deployment rollout is incomplete; rollback to previous revision "
            "permitted with approval"
        ),
    ),
    "high_utilization": ScenarioDefinition(
        scenario="high_utilization",
        risk_level=RiskLevel.MEDIUM,
        outcome=DecisionOutcome.REQUIRES_APPROVAL,
        allowlisted_actions=(ActionType.UPDATE_RESOURCE_LIMITS,),
        primary_action=ActionType.UPDATE_RESOURCE_LIMITS,
        expected_outcome="Workload resource limits are raised within bounded limits",
        rollback_note="Re-apply previous resource limits from the recorded deployment evidence",
        reason=(
            "Workload resource utilization is above threshold; bounded limit update with approval"
        ),
    ),
    "node_not_ready": ScenarioDefinition(
        scenario="node_not_ready",
        risk_level=RiskLevel.HIGH,
        outcome=DecisionOutcome.DENY,
        allowlisted_actions=(),
        primary_action=None,
        expected_outcome="No automated change; escalate to human operator",
        rollback_note="Not applicable",
        reason="Node-level drain is not an allowlisted action; escalate to human operator",
    ),
    "pvc_capacity": ScenarioDefinition(
        scenario="pvc_capacity",
        risk_level=RiskLevel.HIGH,
        outcome=DecisionOutcome.DENY,
        allowlisted_actions=(),
        primary_action=None,
        expected_outcome="No automated change; storage operations are destructive and out of scope",
        rollback_note="Not applicable",
        reason="Persistent storage operations are not allowlisted; escalate to human operator",
    ),
    "service_availability": ScenarioDefinition(
        scenario="service_availability",
        risk_level=RiskLevel.MEDIUM,
        outcome=DecisionOutcome.REQUIRES_APPROVAL,
        allowlisted_actions=(ActionType.RESTART_DEPLOYMENT,),
        primary_action=ActionType.RESTART_DEPLOYMENT,
        expected_outcome="Deployment rolls out fresh pods serving the Service endpoints",
        rollback_note="Previous ReplicaSet remains available for rollback",
        reason="Service backends are unhealthy; deployment restart permitted with approval",
    ),
}


@dataclass(frozen=True)
class EvidenceSnapshot:
    """Deterministic evidence snapshot used for policy evaluation."""

    evidence_uid: str
    source: str
    kind: str
    title: str
    summary: str
    data: dict[str, Any]
    collected_at: datetime


@dataclass(frozen=True)
class PolicyInput:
    """All deterministic inputs to a policy evaluation."""

    scenario: str | None
    incident_id: int
    investigation_id: int | None
    investigation_status: str
    hypothesis: str
    evidence: tuple[EvidenceSnapshot, ...]
    namespace: str | None
    target_name: str | None
    parameters: dict[str, Any]
    allowed_namespaces: tuple[str, ...]
    now: datetime | None = None
    evidence_max_age_seconds: int = 300


@dataclass(frozen=True)
class PolicyDecision:
    """Deterministic policy decision."""

    decision_id: str
    scenario: str
    risk_level: RiskLevel
    outcome: DecisionOutcome
    allowlisted_actions: tuple[ActionType, ...]
    requires_approval: bool
    reasoning: str
    preconditions: dict[str, bool]
    evidence_hash: str
    policy_version: str
    created_at: datetime


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _normalize_datetime(value: datetime) -> str:
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.replace(tzinfo=None).isoformat(timespec="microseconds")


def parse_memory_mi(value: Any) -> int | None:
    """Parse a memory quantity expressed in Mi or Gi into Mi."""

    if not isinstance(value, str):
        return None
    match = _MEMORY_PATTERN.fullmatch(value)
    if match is None:
        return None
    amount = int(match.group(1))
    return amount * 1024 if match.group(2) == "Gi" else amount


def parse_cpu_millicores(value: Any) -> int | None:
    """Parse a CPU quantity expressed in millicores (``250m``)."""

    if not isinstance(value, str):
        return None
    match = _CPU_PATTERN.fullmatch(value)
    if match is None:
        return None
    return int(match.group(1))


def validate_action_parameters(action: ActionType | str | None, parameters: object) -> list[str]:
    """Validate parameters for an allowlisted action; returns a list of errors."""

    errors: list[str] = []
    if not isinstance(parameters, dict):
        return ["parameters must be an object"]
    try:
        resolved = ActionType(action) if action is not None else None
    except ValueError:
        return [f"unknown action: {action}"]
    if resolved is None:
        return ["action is required"]
    resolved_name = resolved.value

    if resolved_name in (
        ActionType.RESTART_DEPLOYMENT.value,
        ActionType.ROLLBACK_DEPLOYMENT.value,
    ):
        if parameters:
            errors.append(f"unexpected parameters: {sorted(parameters)}")
        return errors

    if resolved_name == ActionType.SCALE_DEPLOYMENT.value:
        allowed = {"replicas"}
        extra = set(parameters) - allowed
        if extra:
            errors.append(f"unexpected parameters: {sorted(extra)}")
        replicas = parameters.get("replicas")
        if not isinstance(replicas, int) or isinstance(replicas, bool):
            errors.append("replicas must be an integer")
        elif not (REPLICAS_MIN <= replicas <= REPLICAS_MAX):
            errors.append(f"replicas must be between {REPLICAS_MIN} and {REPLICAS_MAX}")
        return errors

    if resolved_name == ActionType.UPDATE_RESOURCE_LIMITS.value:
        allowed = {"container", "memory_limit", "cpu_limit", "memory_request", "cpu_request"}
        extra = set(parameters) - allowed
        if extra:
            errors.append(f"unexpected parameters: {sorted(extra)}")
        container = parameters.get("container")
        if not isinstance(container, str) or not _CONTAINER_NAME.fullmatch(container):
            errors.append("container must be a valid DNS label")
        memory_limit = parse_memory_mi(parameters.get("memory_limit"))
        if memory_limit is None:
            errors.append("memory_limit must be a quantity such as 128Mi or 1Gi")
        elif not (MEMORY_MIN_MI <= memory_limit <= MEMORY_MAX_MI):
            errors.append(f"memory_limit must be between {MEMORY_MIN_MI}Mi and {MEMORY_MAX_MI}Mi")
        cpu_limit = parse_cpu_millicores(parameters.get("cpu_limit"))
        if cpu_limit is None:
            errors.append("cpu_limit must be a quantity such as 250m")
        elif not (CPU_MIN_M <= cpu_limit <= CPU_MAX_M):
            errors.append(f"cpu_limit must be between {CPU_MIN_M}m and {CPU_MAX_M}m")
        memory_request = None
        if "memory_request" in parameters:
            memory_request = parse_memory_mi(parameters["memory_request"])
            if memory_request is None:
                errors.append("memory_request has an invalid quantity")
            elif not (MEMORY_MIN_MI <= memory_request <= MEMORY_MAX_MI):
                errors.append(
                    f"memory_request must be between {MEMORY_MIN_MI}Mi and {MEMORY_MAX_MI}Mi"
                )
            elif memory_limit is not None and memory_request > memory_limit:
                errors.append("memory_request cannot exceed memory_limit")
        cpu_request = None
        if "cpu_request" in parameters:
            cpu_request = parse_cpu_millicores(parameters["cpu_request"])
            if cpu_request is None:
                errors.append("cpu_request has an invalid quantity")
            elif not (CPU_MIN_M <= cpu_request <= CPU_MAX_M):
                errors.append(f"cpu_request must be between {CPU_MIN_M}m and {CPU_MAX_M}m")
            elif cpu_limit is not None and cpu_request > cpu_limit:
                errors.append("cpu_request cannot exceed cpu_limit")
        return errors

    errors.append(f"unsupported action: {resolved_name}")
    return errors


def default_parameters_for_action(
    action: ActionType, *, container: str | None = None
) -> dict[str, Any]:
    """Return safe default parameters for a primary action."""

    if action is ActionType.UPDATE_RESOURCE_LIMITS:
        return {
            "container": container or "app",
            "memory_limit": "128Mi",
            "cpu_limit": "250m",
        }
    defaults: dict[ActionType, dict[str, Any]] = {
        ActionType.RESTART_DEPLOYMENT: {},
        ActionType.ROLLBACK_DEPLOYMENT: {},
        ActionType.SCALE_DEPLOYMENT: {"replicas": REPLICAS_MIN + 1},
    }
    return dict(defaults.get(action, {}))


def _evidence_hash(evidence: tuple[EvidenceSnapshot, ...]) -> str:
    payload = [
        {
            "evidence_uid": item.evidence_uid,
            "source": item.source,
            "kind": item.kind,
            "title": item.title,
            "summary": item.summary,
            "data": item.data,
        }
        for item in sorted(evidence, key=lambda e: e.evidence_uid)
    ]
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


class PolicyEngine:
    """Rule-based deterministic policy engine."""

    def __init__(self, policy_version: str = POLICY_VERSION) -> None:
        self.policy_version = policy_version

    def evaluate(self, policy_input: PolicyInput) -> PolicyDecision:
        """Evaluate deterministic inputs and return a policy decision."""

        now = policy_input.now or datetime.now(UTC)
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        scenario_name = (policy_input.scenario or "").strip().lower()
        definition = SCENARIOS.get(scenario_name)
        evidence_hash = _evidence_hash(policy_input.evidence)
        decision_id = f"dec-{uuid.uuid4().hex[:12]}"

        evidence_recent = bool(policy_input.evidence) and all(
            -120
            <= (
                now - item.collected_at.replace(tzinfo=UTC)
                if item.collected_at.tzinfo is None
                else now - item.collected_at
            ).total_seconds()
            <= policy_input.evidence_max_age_seconds
            for item in policy_input.evidence
        )
        target_in_scope = (
            bool(policy_input.namespace)
            and bool(policy_input.target_name)
            and policy_input.namespace in policy_input.allowed_namespaces
            and bool(_DNS_LABEL.fullmatch(policy_input.target_name or ""))
        )
        if definition is None or definition.primary_action is None:
            parameters_valid = not policy_input.parameters
        else:
            parameters_valid = not validate_action_parameters(
                definition.primary_action, policy_input.parameters
            )

        target_identity_present = any(
            item.kind == "deployment"
            and isinstance(item.data, dict)
            and isinstance(item.data.get("uid"), str)
            and bool(item.data["uid"].strip())
            for item in policy_input.evidence
        )
        preconditions: dict[str, bool] = {
            "scenario_known": definition is not None,
            "investigation_completed": policy_input.investigation_status == "completed",
            "hypothesis_present": bool(policy_input.hypothesis.strip()),
            "evidence_present": bool(policy_input.evidence),
            "evidence_fresh": evidence_recent,
            "target_in_scope": target_in_scope,
            "target_identity_present": target_identity_present,
            "parameters_valid": parameters_valid,
        }

        if definition is None:
            return PolicyDecision(
                decision_id=decision_id,
                scenario=scenario_name or "unknown",
                risk_level=RiskLevel.HIGH,
                outcome=DecisionOutcome.DENY,
                allowlisted_actions=(),
                requires_approval=False,
                reasoning=f"Unknown scenario '{scenario_name or 'unknown'}': default deny",
                preconditions=preconditions,
                evidence_hash=evidence_hash,
                policy_version=self.policy_version,
                created_at=now,
            )

        if definition.outcome is DecisionOutcome.DENY:
            return PolicyDecision(
                decision_id=decision_id,
                scenario=definition.scenario,
                risk_level=definition.risk_level,
                outcome=DecisionOutcome.DENY,
                allowlisted_actions=(),
                requires_approval=False,
                reasoning=f"Policy {self.policy_version}: {definition.reason}",
                preconditions=preconditions,
                evidence_hash=evidence_hash,
                policy_version=self.policy_version,
                created_at=now,
            )

        failed = [name for name, passed in preconditions.items() if not passed]
        if failed:
            return PolicyDecision(
                decision_id=decision_id,
                scenario=definition.scenario,
                risk_level=definition.risk_level,
                outcome=DecisionOutcome.DENY,
                allowlisted_actions=(),
                requires_approval=False,
                reasoning=(
                    f"Policy {self.policy_version}: precondition failure ({', '.join(failed)}); "
                    "default deny"
                ),
                preconditions=preconditions,
                evidence_hash=evidence_hash,
                policy_version=self.policy_version,
                created_at=now,
            )

        unsafe = [
            action for action in definition.allowlisted_actions if action not in ALLOWLISTED_ACTIONS
        ]
        if unsafe:
            raise RuntimeError("Scenario definition references a non-allowlisted action")

        outcome = definition.outcome
        requires_approval = outcome is DecisionOutcome.REQUIRES_APPROVAL
        return PolicyDecision(
            decision_id=decision_id,
            scenario=definition.scenario,
            risk_level=definition.risk_level,
            outcome=outcome,
            allowlisted_actions=definition.allowlisted_actions,
            requires_approval=requires_approval,
            reasoning=f"Policy {self.policy_version}: {definition.reason}",
            preconditions=preconditions,
            evidence_hash=evidence_hash,
            policy_version=self.policy_version,
            created_at=now,
        )


def plan_hash_payload(
    *,
    plan_id: str,
    decision_id: str,
    incident_id: int,
    action: str,
    namespace: str,
    target_name: str,
    target_uid: str | None,
    parameters: dict[str, Any],
    risk_level: str,
    policy_version: str,
    evidence_ids: list[str],
    expected_outcome: str,
    rollback_note: str | None,
    expires_at: datetime,
) -> dict[str, Any]:
    """Build the canonical payload covered by the remediation plan hash."""

    return {
        "plan_id": plan_id,
        "decision_id": decision_id,
        "incident_id": incident_id,
        "action": action,
        "namespace": namespace,
        "target_name": target_name,
        "target_uid": target_uid,
        "parameters": parameters,
        "risk_level": risk_level,
        "policy_version": policy_version,
        "evidence_ids": sorted(evidence_ids),
        "expected_outcome": expected_outcome,
        "rollback_note": rollback_note,
        "expires_at": _normalize_datetime(expires_at),
    }


def compute_plan_hash(payload: dict[str, Any]) -> str:
    """Compute the SHA256 hash of a remediation plan payload."""

    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RemediationPlan:
    """Immutable remediation plan bound to a policy decision."""

    plan_id: str
    decision_id: str
    incident_id: int
    action: ActionType
    namespace: str
    target_name: str
    target_uid: str | None
    parameters: dict[str, Any]
    risk_level: RiskLevel
    policy_version: str
    evidence_ids: tuple[str, ...]
    expected_outcome: str
    rollback_note: str | None
    expires_at: datetime
    plan_hash: str

    def hash_payload(self) -> dict[str, Any]:
        """Return the canonical payload used to compute ``plan_hash``."""

        return plan_hash_payload(
            plan_id=self.plan_id,
            decision_id=self.decision_id,
            incident_id=self.incident_id,
            action=self.action.value,
            namespace=self.namespace,
            target_name=self.target_name,
            target_uid=self.target_uid,
            parameters=self.parameters,
            risk_level=self.risk_level.value,
            policy_version=self.policy_version,
            evidence_ids=list(self.evidence_ids),
            expected_outcome=self.expected_outcome,
            rollback_note=self.rollback_note,
            expires_at=self.expires_at,
        )

    def verify_hash(self) -> bool:
        """Return True when the stored hash matches the plan content."""

        return compute_plan_hash(self.hash_payload()) == self.plan_hash

    def is_expired(self, now: datetime | None = None) -> bool:
        """Return True when the plan is past its expiry."""

        current = now or datetime.now(UTC)
        expires = self.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return current > expires


def build_plan(
    decision: PolicyDecision,
    *,
    incident_id: int,
    namespace: str,
    target_name: str,
    target_uid: str | None,
    parameters: dict[str, Any],
    evidence_ids: list[str],
    ttl_seconds: int = 86400,
    now: datetime | None = None,
) -> RemediationPlan:
    """Build a hash-bound immutable plan from an approval-eligible decision."""

    definition = SCENARIOS.get(decision.scenario)
    if definition is None:
        raise ValueError("Decision has no primary allowlisted action")
    if decision.outcome is DecisionOutcome.DENY or definition.primary_action is None:
        raise ValueError("Cannot build a plan for a DENY decision")
    errors = validate_action_parameters(definition.primary_action, parameters)
    if errors:
        raise ValueError("Invalid plan parameters: " + "; ".join(errors))

    plan_id = f"plan-{uuid.uuid4().hex[:12]}"
    created_at = now or datetime.now(UTC)
    expires_at = created_at + timedelta(seconds=ttl_seconds)
    payload = plan_hash_payload(
        plan_id=plan_id,
        decision_id=decision.decision_id,
        incident_id=incident_id,
        action=definition.primary_action.value,
        namespace=namespace,
        target_name=target_name,
        target_uid=target_uid,
        parameters=parameters,
        risk_level=decision.risk_level.value,
        policy_version=decision.policy_version,
        evidence_ids=evidence_ids,
        expected_outcome=definition.expected_outcome,
        rollback_note=definition.rollback_note,
        expires_at=expires_at,
    )
    return RemediationPlan(
        plan_id=plan_id,
        decision_id=decision.decision_id,
        incident_id=incident_id,
        action=definition.primary_action,
        namespace=namespace,
        target_name=target_name,
        target_uid=target_uid,
        parameters=parameters,
        risk_level=decision.risk_level,
        policy_version=decision.policy_version,
        evidence_ids=tuple(sorted(evidence_ids)),
        expected_outcome=definition.expected_outcome,
        rollback_note=definition.rollback_note,
        expires_at=expires_at,
        plan_hash=compute_plan_hash(payload),
    )
