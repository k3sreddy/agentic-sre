# Staff Infrastructure Engineer — 20–30 Minute Demo Script

**Purpose:** a structured technical interview presentation for the Agentic SRE platform, built entirely on executed evidence from the 2026-12-28 live walkthrough.
**Companion docs:** [`DEMO_WALKTHROUGH.md`](DEMO_WALKTHROUGH.md) (full commands/outputs) · [`ARCHITECTURE_DEEP_DIVE.md`](ARCHITECTURE_DEEP_DIVE.md) · [`SECURITY_AND_GOVERNANCE_GUIDE.md`](SECURITY_AND_GOVERNANCE_GUIDE.md)

> Every number and output in this script was observed in a live run. Where a step cannot run in the interview room (no Ollama, no Jenkins server), that is stated as an environmental limitation — never disguised.

---

## Timing plan

| Min | Section | What you show |
|---|---|---|
| 0–3 | Problem framing + architecture | One diagram, one sentence per box |
| 3–8 | Live happy path (Stages A–I) | Alert → … → resolved, against real kind cluster |
| 8–13 | Security boundaries | RBAC 403, four-eyes, hash binding, redaction |
| 13–18 | Failure modes | 13/13 suite + the 12/13 incident you root-caused |
| 18–23 | Engineering rigor | Tests, scans, five-role review, honest limitations |
| 23–28 | Architecture deep dive + Q&A | Data flow, policy engine, audit chain |
| 28–30 | Wrap | What you'd do next (pre-production backlog) |

---

## Section 1 — Problem framing (3 min)

**Say:** "Agentic SRE investigates Kubernetes incidents with AI assistance and executes **only** policy-authorized, human-approved remediation. The core design tension: you want automation speed without letting an LLM — or any single human — trigger privileged cluster changes."

**The pipeline (point at `ARCHITECTURE_DEEP_DIVE.md` diagram):**

```
Alert → Incident → Evidence → AI Investigation → Deterministic Policy
      → Human Approval → Allowlisted K8s Execution → Independent Recovery Verification → Hash-chained Audit
```

**Three-sentence architecture:** FastAPI + SQLAlchemy (PostgreSQL in Compose, SQLite in tests) owns the workflow state machine; a deterministic policy engine with a static scenario table converts investigations into narrow allowlisted plans; an executor with UID-drift checks and atomic approval consumption performs at most four typed actions against Kubernetes, after which an independent verifier re-reads live cluster state — everything lands in a hash-chained audit log.

**Anticipated question — "Why not let the AI just fix things?"**
"Authorization never depends on the LLM. Scenario selection comes from alert *labels*; the allowlist comes from a static table; failed preconditions return default-deny. The model's hypothesis is evidence for a *human* approver, nothing more. Tests pin that the hypothesis cannot override the decision or widen the allowlist (`tests/policy/test_policy.py`)."

---

## Section 2 — Live happy path (5 min)

Run against the demo API (`127.0.0.1:8001`, Compose Postgres + real `kind-agentic-sre`). Full commands in `DEMO_WALKTHROUGH.md` Stages A–I. The one-liner narrative while it runs:

1. **Alert** — `POST /api/v1/alerts` with a `secret_token` label → **observed:** persisted as `[REDACTED]` (redaction at ingestion), incident auto-created with `scenario=crashloopbackoff` from labels.
2. **Evidence** — `POST …/evidence` → 3 items from the live cluster, including the deployment **UID `9a25a335…`** (this is what later binds the plan and defeats UID drift).
3. **Investigation** — Ollama not installed → **observed:** `error_type: provider_unavailable`, deterministic baseline hypothesis retained, confidence 0.0. "Graceful degradation, not silent failure."
4. **Policy** — **observed:** `requires_approval`, risk medium, allowlist `['restart_deployment','update_resource_limits']`, plan `plan-1519a2856055` with SHA256 `f3894061…`, target UID bound, 24h expiry.
5. **Approval** — operator attempting the decision → **observed:** `403 forbidden: role required: one of approver, admin`. Approver succeeds → persisted `requested_by=local-operator`, `approver=local-approver` (**four-eyes**).
6. **Execution** — **observed:** `succeeded` in 64.6 ms; generation `30→31`, resourceVersion `38921→44685`; kubectl confirms new pod `web-788cb94bff-xf9tt`. Timestamps: approval `consumed_at=08:13:51.558` **before** `started_at=08:13:51.602` — atomic single-use claim ahead of mutation.
7. **Verification** — **observed:** `overall_status=recovered`, 4 applicable checks from fresh reads, PVC check excluded as non-applicable (not counted as a pass).
8. **Dashboard/audit** — **observed:** totals + `audit_chain: {valid: true, event_count: 20}`; SQL chain check `10/10 links`.

**Punchline:** "Executor success and recovery success are different facts. The verifier never trusts the executor — it re-reads the cluster."

---

## Section 3 — Security boundaries (5 min)

Show, don't tell (all observed 2026-12-28):

| Control | Evidence you can run |
|---|---|
| RBAC four-eyes | operator POST to decision → `403` (above) |
| No anonymous access | no token → `401 {"error":{"code":"unauthorized"…}}` |
| Viewer least privilege | viewer POST to approval decision → `403` |
| Input validation | decision literal `approved` → `validation_error` / `literal_error: Input should be 'approve' or 'reject'` |
| Redaction | alert label `secret_token` → `[REDACTED]` **in the database row** |
| Hash-bound approval | plan hash identical across plan, approval, execution rows (`f3894061…`) |
| Least-privilege K8s RBAC | `infrastructure/kubernetes/base/rbac.yaml`: namespaced Role, `resourceNames` patch restricted to `web`/`crash-demo`, no Secret read, no create/delete |
| No shell in the executor | grep of `src/` for `subprocess|os.system|eval|exec` → no matches; gateway Protocol has no delete/create/exec methods |
| Audit tamper evidence | `GET /api/v1/audit/verify` → `{"valid":true,…}`; tests mutate rows and detection fails the chain |

**Say:** "The governance layer is also part of the security model: six OpenCode agents with enforced write scopes — security-owned docs can't be edited by other agents, `.env` is unreadable, egress tools are denied. A review gate can't be overridden without a documented resolution."

---

## Section 4 — Failure modes (5 min)

```bash
bash scripts/run_kind_demo.sh
```
**Observed:** `13/13 passed`, persisted to `docs/demo-results.json`.

The four questions interviewers ask here:

1. **"Show me a failure you caused and fixed."**
   "This run initially produced **12/13** — `failed_recovery_verification` failed. I root-caused it: the fresh crash-demo pod reports `Running/Ready=True` for ~0.5–1 s *before* `exit 1` executes; the scenario's fixed 3-second sleep raced that window (proved with 200 ms polling: `ready=True restarts=0` → `ready=False restarts=1` within one second). The verifier was *correct* — it was a **harness timing race**. Fixed by polling for the actual failure signal; every assertion preserved; QA independently reviewed → APPROVE; rerun → 13/13."

2. **"What happens when the Kubernetes API dies mid-execution?"**
   "`kubernetes_api_unavailable` scenario: execution fails cleanly, `execution_status=failed`, error `simulated Kubernetes API outage`, attempts recorded, audit chain still valid. Fail-closed, no partial mutation."

3. **"What if the LLM is wrong or malicious?"**
   "Unknown scenario → DENY with empty allowlist; prompt-injection flag; citation subset enforced; evidence neutralized before prompting. And when Ollama is simply down — observed live — the deterministic baseline runs and confidence drops to 0.0."

4. **"What about duplicate approvals/executions?"**
   "Unique `idempotency_key` (`approval:plan`), atomic `UPDATE … WHERE consumed_at IS NULL` with rowcount check, `IntegrityError` backstop — race-tested: exactly one mutation."

---

## Section 5 — Engineering rigor (5 min)

State these as **observed results** (all executed 2026-12-28):

- **Tests:** `259 passed`, coverage **92.69%** (gate ≥90), 10.8 s — includes 3 kind E2E tests and 1 live-PostgreSQL integration test (the rest run on in-memory SQLite — *say this proactively; it's the honest nuance*).
- **Quality gates:** `ruff check` clean (71 files), `ruff format --check` clean, `mypy src` clean (51 files).
- **Security scanners:** semgrep `0 findings`, gitleaks `no leaks` (1.12 MB), trivy config `0`, trivy fs on `poetry.lock` `0`.
- **Compose:** 3/3 containers healthy, `/health/ready` → `database:ok, redis:ok`.
- **Jenkins:** 14-stage Jenkinsfile **statically validated** (`scripts/validate_jenkinsfile.py`) — *honesty:* no Jenkins server exists locally; no build was executed.
- **Independent review:** five specialist roles — QA **APPROVE**; Python/Kubernetes/Security **APPROVE WITH FINDINGS**; Architect **ACCEPT WITH FINDINGS**; **0 BLOCKERs**; every attached condition dispositioned with executed evidence (M-1 redaction fix + 13 regression tests; M-2 doc reconciliation across 12 files).

---

## Section 6 — Deep-dive talking points (5 min)

Prepare these answers; each has a file pointer:

- **"Walk me through one request end to end."** → `api/routes/workflow.py` → `workflow/service.py` (evidence at 612, approval claim at 1387–1456) → `policy/__init__.py` (preconditions 392–406) → `execution/executor.py` → `recovery/verifier.py` → `audit.py`.
- **"How is the audit chain built?"** → `prev_hash`/`event_hash` per event, unique constraint on `prev_hash`, PG append-only trigger (migration `0002`) + advisory lock; verify via `GET /api/v1/audit/verify` or the SQL lag check (observed 10/10).
- **"What's in the plan hash?"** → canonical JSON of action/namespace/target/parameters/evidence IDs, SHA256; recomputed at request, decision, and execution.
- **"What would you change before production?"** → the honest backlog: auth rate limiting (L-1), PostgreSQL + external audit anchor (L-4), CI scope expansion (L-8), stuck-execution reaper (W1), non-atomic approval decision write (W2), NetworkPolicy, incident state machine. All recorded in `docs/DECISIONS.md`.
- **"Why no Helm/Ansible/Terraform?"** → out of scope by explicit project authorization; plain manifests keep the demo auditable and local-only.
- **"How do you know the docs aren't lying?"** → the 2026-12-28 completion audit reconciled 12 stale docs; `docs/COMPLETION_AUDIT_REPORT.md` lists every defect found *in prior claims* and its resolution.

---

## Likely interview questions & crisp answers

1. **"How do you prevent the LLM from taking action?"** — Deterministic separation: labels → scenario; static allowlist; precondition gate with default-deny; human approval; tests pin it (`tests/policy/test_policy.py:167,180`).
2. **"Idempotency?"** — Unique idempotency key per approval:plan, pre-check + atomic claim + IntegrityError backstop; race test asserts exactly one mutation.
3. **"How do you verify recovery independently?"** — Fresh gateway reads at verification time; executor output never consumed; non-applicable checks excluded; four outcomes; `resolved_at` only on `recovered`.
4. **"Secret handling?"** — `.env` denied to agents, gitleaks in CI, ingestion/audit/log redaction (incl. compound keys post-M-1), production fail-closed 503 without tokens, dev tokens are documented non-secrets.
5. **"What broke during your audit?"** — Three honest answers: an E2E scenario failed (harness race, fixed, QA-approved); a test claim was overstated ("against PostgreSQL" — corrected wording); a real redaction gap M-1 (fixed + 13 regression tests + security re-review).
6. **"Scalability limits?"** — Single-process API, SQLite in kind, O(n) audit verification (W6), no rate limiting (L-1): all documented; designed for local demo scale, honestly stated.

---

## Closing line (30 s)

"The through-line of this project: **every privileged action is bounded four ways** — deterministic policy, human approval, atomic consumption with hash binding, and independent post-verification — and everything is reconstructible from a tamper-evident audit chain. The limitations are written down, not hidden: that's what makes the verified parts trustworthy."
