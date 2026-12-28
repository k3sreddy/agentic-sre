# ADR-0002: Evidence-first AI and deterministic policy

- **Status:** Accepted
- **Date:** 2026-12-26
- **Implementation:** Implemented as of 2026-12-28 (audited) — the original note *"Planned for
  Phases 4–6; no LLM or policy code exists in Phase 1"* is **stale**: LLM adapters, evidence
  handling, the deterministic policy engine, typed execution handlers and schema validation all
  exist in the tree (see `tests/policy/`, `tests/unit/test_llm.py`, `src/agentic_sre/`).
  Residual not-implemented item: policy is not re-evaluated a second time at execution time.

## Context

Kubernetes telemetry contains untrusted content (pod logs, labels, annotations and events) that may
include prompt-injection attempts. LLM output can be malformed, hallucinated or unsafe. An SRE
platform must not let a probabilistic model directly authorize or execute infrastructure changes.

## Decision

1. Deterministic collectors gather bounded, redacted infrastructure evidence before any LLM call.
2. Evidence records receive stable IDs that are persisted with source and timestamp metadata.
3. The LLM is limited to schema-validated root-cause hypotheses, constrained planning from an action
   catalog and grounded narrative text. Findings must cite existing evidence IDs; unknown citations
   are rejected. LLMs may use only typed read-only tools, with vetted metric query templates rather
   than arbitrary queries.
4. Invalid, unavailable or timed-out model output falls back to deterministic findings or an
   explicit missing-evidence state. Model confidence is informational and never authorizes action.
5. A deterministic policy engine decides allow, require approval or deny. It does not call an LLM.
6. Execution handlers are typed, allowlisted and server-bound to incident targets. There is no
   arbitrary shell or raw Kubernetes patch interface, and no LLM-generated command is executed.

## Consequences

- Core investigation and policy remain testable without a model.
- A model outage degrades analysis quality but cannot bypass security controls.
- Prompt and model versions, structured outputs and output hashes are stored for audit; hidden
  chain-of-thought is not stored.
- Some operational flexibility is traded for safety. New remediation actions require code, tests and
  policy review rather than prompt changes.
