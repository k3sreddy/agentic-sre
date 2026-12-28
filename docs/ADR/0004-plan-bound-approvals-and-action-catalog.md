# ADR-0004: Plan-bound approvals and allowlisted action catalog

- **Status:** Accepted
- **Date:** 2026-12-26
- **Implementation:** Implemented as of 2026-12-28 (audited) — the original note *"Planned for
  Phases 6–7"* is **stale**. Immutable plans, hash-bound single-use approvals, the allowlisted
  action catalog and executor revalidation exist and are covered by tests and the 13/13 demo.
  **NOT implemented (marked explicitly):** dry-run of plans and rate limits do not exist anywhere
  in `src/` (verified: no `dry_run`/`rate_limit` matches); policy is not re-evaluated at execution
  time; approval *decision* persistence is not atomic (follow-up W2).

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

  **Correction (2026-12-28):** the two claims above about *rate limits* and *dry-run* are **false
  for the current tree** — neither is implemented (no `rate_limit` or `dry_run` code exists in
  `src/`). Rate limiting is pre-production requirement L-1. The remaining claims (single-use
  approval consumption, plan-hash/UID revalidation before mutation, escalation on failed recovery,
  separately authorized rollback) are implemented and tested; note that the approval *decision
  write* itself is not atomic (follow-up W2).

## Consequences

- Any material change requires re-approval, adding friction to incident response in exchange for
  precise authorization.
- Action handlers can be simple, tested and idempotent because their input space is narrow.
- Operators still need normal Kubernetes access outside the platform for emergencies; no break-glass
  path is exposed through the platform in the initial implementation.
