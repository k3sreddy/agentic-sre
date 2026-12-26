# ADR-0004: Plan-bound approvals and allowlisted action catalog

- **Status:** Accepted
- **Date:** 2026-12-26
- **Implementation:** Planned for Phases 6–7

## Context

An approval for “restart the deployment” is ambiguous if the target, parameters or plan change after
approval. Replay and race conditions can also cause duplicate remediation. Arbitrary remediation
actions would be difficult to validate and audit.

## Decision

- Plans are immutable after submission. A cryptographic hash binds typed actions, target resource
  UID, parameters, preconditions, risk, expected effect and rollback strategy.
- Risk classes: R0 read-only (automatic), R1 non-mutating notification (policy may allow), R2
  service-affecting but bounded actions (operator request plus a different human approver), R3
  disruptive actions (not in the initial catalog and denied).
- Initial R2 actions: restart a Deployment via rollout annotation, scale within configured bounds,
  and roll back to a previously observed revision. No pod deletion, exec, arbitrary patch, secret
  access or node mutation.
- Approvals are expiring, single-use and atomically consumed. The executor revalidates the plan hash,
  approval, policy, rate limits and target UID immediately before mutation. Drift marks the action
  stale instead of acting on a different resource.
- Dry-run is supported. Failed recovery is escalated; rollback is a separately authorized plan.

## Consequences

- Any material change requires re-approval, adding friction to incident response in exchange for
  precise authorization.
- Action handlers can be simple, tested and idempotent because their input space is narrow.
- Operators still need normal Kubernetes access outside the platform for emergencies; no break-glass
  path is exposed through the platform in the initial implementation.
