# Evidence Mapping — Scene → Implemented Functionality

Each demo scene maps to real code, real captured output and the tests that pin the behaviour.
Repository: `github.com/k3sreddy/agentic-sre`. Captured transcripts: `evidence/` (this folder).

| Scene | On-screen claim | Implementation (repo) | Executed evidence (this run) | Automated coverage |
|---|---|---|---|---|
| 1 — Intro | Platform scope, pipeline, local-only | `docs/ARCHITECTURE.md`, `README.md` | Environment verified: kind `agentic-sre` (`web` 1/1, `crash-demo` CrashLoopBackOff), Compose stack healthy | `tests/integration/test_manifests.py` (16 tests incl. local-only monitoring assertions) |
| 2 — Incident detection | Alert ingested → incident created; secret labels redacted | `src/agentic_sre/api/routes/alerts.py`, alert ingestion + redaction in `src/agentic_sre/core/` | `evidence/scene2-alert.txt`: alert `public-demo-crashloop-001`, `secret_token: "[REDACTED]"`, incident #10 `open`, `duplicate: false` | Redaction + idempotent-ingest unit tests in `tests/` |
| 3 — Evidence & AI | Evidence from live cluster; real inference vs. labelled fallback | `src/agentic_sre/investigation/` (Ollama provider, citation validation, deterministic baseline) | `evidence/scene3-evidence.txt` (3 items), `scene3-evidence-investigation-fallback.txt` (`provider_unavailable`, confidence 0.0), `scene3b-ai-investigation-warm.txt` (`provider: ollama`, `success: true`, confidence 0.9, 3/3 citations, 12.529 s) | `demonstration.py` scenarios `ollama_unavailable`, `invalid_investigation_output`, `invalid_evidence_reference` (suite 13/13) |
| 4 — Governance | Deterministic `requires_approval` + four-eyes RBAC denial | `src/agentic_sre/policy/` (deterministic engine, allowlist, evidence/plan hash binding), `src/agentic_sre/api/routes/approvals.py` (role check) | `evidence/scene4-policy.txt` (outcome, allowlist, evidence hash `a5e16370…`, plan `plan-ed5aabb03108`), `scene4-approval.txt` (operator → `forbidden: role required: one of approver, admin`; approver → `approved`) | `policy_denial`, `rejected_approval`, `modified_remediation_plan` scenarios |
| 5 — Kubernetes remediation | Approved allowlisted action really executed | `src/agentic_sre/execution/k8s.py` (allowlist enforcement, idempotency key = approval:plan) | `evidence/scene5-execution.txt`: `exec-282ed981f350` `succeeded` 22.0 ms; independent `kubectl` before `generation=46` → after `generation=47`, new pod | `happy_path_kind_recovery` (real kind cluster), `duplicate_execution` scenarios |
| 6 — Recovery verification | Independent re-query gates resolution | `src/agentic_sre/verification/` (rollout, pod readiness, resource health, service endpoints, PVC capacity) | `evidence/scene6-recovery.txt`: `overall_status: recovered`, 4 applicable checks, `pvc_capacity applicable: false`; incident → `resolved` | `verification_failed_unavailable` scenario (failure path stays failed) |
| 7 — Audit | Hash-chained, verifiable audit trail | `src/agentic_sre/audit/` (hash chain + verify endpoint) | `evidence/scene7-audit.txt`: `valid: true`, `event_count: 66`; dashboard `audit_chain.valid: true`; incident #10 `resolved` with `resolved_at` | Chain-integrity tests in `tests/`; `/api/v1/audit/verify` asserted in the demo suite |
| 8 — Closing | The five-line message + repo URL | — | 13/13 E2E scenarios passed (`evidence/kind-demo-suite.txt`, exit 0) | `docs/demo-results.json` (`summary: {total: 13, passed: 13, failed: 0}` from this run) |

## Asset provenance

| Asset | Built from |
|---|---|
| `agentic-sre-v1-linkedin-demo.mp4` | 8 HTML scenes rendered from the transcripts above; frame-by-frame PSNR verification against the source PNGs |
| `agentic-sre-v1-linkedin-hero.png` | Title/message block + **real** CDP screenshot of `/dashboard` against the live API (11 incident rows, audit chain valid) |
| `agentic-sre-v1-incident-workflow.png` | Hand-built diagram restricted to implemented stages (no aspirational boxes) |
| `agentic-sre-v1-recovery-verification.png` | Scene 6 frame (actual `verify-recovery` output) |
