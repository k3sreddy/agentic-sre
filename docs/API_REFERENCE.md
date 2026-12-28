# API Reference — Agentic SRE API

Complete reference for every operation exposed by the running API (FastAPI title
`Agentic SRE API`, version `0.1.0`).

**Scope:** all 32 operations across the 29 paths published in the OpenAPI schema
(`/openapi.json`, interactive docs at `/docs` outside production). The same-origin HTML
dashboard shell `GET /dashboard` exists but is registered with `include_in_schema=False`,
so it is described at the end and is not part of the 29 schema paths.

**Companion documents:** [`OPERATOR_RUNBOOK.md`](OPERATOR_RUNBOOK.md),
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md), [`ARCHITECTURE_DEEP_DIVE.md`](ARCHITECTURE_DEEP_DIVE.md),
[`CODEBASE_GUIDE.md`](CODEBASE_GUIDE.md), [`SECURITY_AND_GOVERNANCE_GUIDE.md`](SECURITY_AND_GOVERNANCE_GUIDE.md),
[`DEMO_WALKTHROUGH.md`](DEMO_WALKTHROUGH.md), [`STAFF_ENGINEER_DEMO_SCRIPT.md`](STAFF_ENGINEER_DEMO_SCRIPT.md).

**Evidence labels:** examples labelled **observed 2026-12-28** were captured during the live
walkthrough; all other request/response examples are **schema-derived** (constructed from the
Pydantic request models in `src/agentic_sre/api/schemas/` and the response serializers in
`src/agentic_sre/workflow/service.py`) and show field names/types accurately, with illustrative
values.

---

## 1. Base URL and conventions

- Base URL (local Compose): `http://127.0.0.1:8000` (loopback only — see
  [`OPERATOR_RUNBOOK.md`](OPERATOR_RUNBOOK.md) Procedure 4).
- All workflow endpoints are prefixed `/api/v1`. Health endpoints are at `/health…`;
  metrics at `/metrics`.
- Request and response bodies are JSON (`application/json`) except `GET /metrics`
  (Prometheus plain text) and `GET /dashboard` (HTML).
- Collection responses use `{"items": [...]}` (schema-derived from route handlers in
  `src/agentic_sre/api/routes/workflow.py`).

## 2. Authentication

### 2.1 Bearer tokens

Every `/api/v1/**` endpoint and `GET /metrics` requires an `Authorization: Bearer <token>`
header. Missing/invalid tokens produce **401** with `WWW-Authenticate: Bearer`
(observed 2026-12-28: 401 without token). Health endpoints and the HTML dashboard shell do
not require auth.

Built-in development tokens are enabled outside production when `AGENTIC_SRE_AUTH_TOKENS`
is unset. The four local dev tokens are already public in the repository
(`src/agentic_sre/core/security.py`) and were used in the live walkthrough:

| Token (local dev only) | Username | Role(s) |
|---|---|---|
| `local-dev-viewer-token` | `local-viewer` | `viewer` |
| `local-dev-operator-token` | `local-operator` | `operator` |
| `local-dev-approver-token` | `local-approver` | `approver` |
| `local-dev-admin-token` | `local-admin` | `admin` |

Outside production, if authentication cannot be configured (bad `AGENTIC_SRE_AUTH_TOKENS`
JSON), protected endpoints return **503** `service_unavailable` with message
`authentication is not configured` while health endpoints stay up. Production refuses
built-in dev tokens entirely: binding a non-loopback host with dev tokens requires the
explicit `AGENTIC_SRE_ALLOW_DEV_TOKENS_ON_NON_LOOPBACK=true` opt-in (local demo only).
(source: `src/agentic_sre/api/auth.py`, `src/agentic_sre/api/app.py`,
`src/agentic_sre/core/security.py`)

### 2.2 Roles and required roles per operation

Roles: `viewer`, `operator`, `approver`, `admin`. A dependency requires the caller to hold
**at least one** of the listed roles (source: `require_roles` in
`src/agentic_sre/api/auth.py`).

| Role set | Roles accepted | Used by |
|---|---|---|
| Read | `viewer`, `operator`, `approver`, `admin` | all `GET` workflow endpoints, `GET /metrics` |
| Operate | `operator`, `admin` | `POST /alerts`, evidence/investigate/evaluate-policy/verify-recovery, `POST /plans/{id}/approval-requests`, `POST /executions` |
| Approve | `approver`, `admin` | `POST /approvals/{id}/decision` |

Insufficient role → **403** `forbidden`, message `role required: one of …`
(observed 2026-12-28: viewer token on a privileged POST → 403).

### 2.3 Four-eyes / separation of duties

- The approval **requester cannot decide their own approval**: if the decision actor equals
  `requested_by`, the API returns **403** `self_approval_forbidden` (username equality —
  limitation W7 in [`DECISIONS.md`](DECISIONS.md); enforced in
  `RemediationService.decide_approval`).
- An `approver` cannot execute (execution requires operator/admin); an `operator` cannot
  approve (decision requires approver/admin). `admin` holds both operate and approve, but
  the self-approval check still applies to `admin`.
- Execution additionally enforces single-use approvals (atomic `consumed_at` claim), plan
  hash re-verification and TTL expiry — see §5.9.

## 3. Error format

All error responses share one envelope (source: exception handlers in
`src/agentic_sre/api/app.py`):

```json
{
  "error": {
    "code": "not_found",
    "message": "incident 42 was not found",
    "request_id": "6f1c2a8e-…"
  }
}
```

Request/validation errors add a `details` array:

```json
{
  "error": {
    "code": "validation_error",
    "message": "request validation failed",
    "details": [
      {"location": ["body", "decision"], "message": "Input should be 'approve' or 'reject'", "type": "literal_error"}
    ],
    "request_id": "…"
  }
}
```

**HTTP status → default `code` mapping** (used when a service did not set a specific code):

| Status | `code` |
|---|---|
| 400 | `bad_request` |
| 401 | `unauthorized` |
| 403 | `forbidden` |
| 404 | `not_found` |
| 405 | `method_not_allowed` |
| 409 | `conflict` |
| 422 | `validation_error` |
| 503 | `service_unavailable` |
| 500 | `internal_error` (message fixed: `An unexpected error occurred.`) |

Workflow-layer errors override `code` with a specific value while keeping the status class,
for example: `plan_tampered`, `plan_expired`, `invalid_plan_state`, `approval_not_pending`,
`self_approval_forbidden`, `approval_expired`, `approval_plan_mismatch`,
`plan_not_awaiting_approval`, `approval_not_approved`, `approval_already_used`,
`plan_not_executable`, `duplicate_execution`, `action_not_allowlisted`,
`not_found` (404), `validation_error` (422), `forbidden` (403), `conflict` (409)
(source: `ServiceError` subclasses and call sites in `src/agentic_sre/workflow/service.py`).

## 4. Correlation IDs

`RequestContextMiddleware` (source: `src/agentic_sre/api/middleware.py`) processes every
request:

- Incoming `X-Request-ID` is echoed if it matches `^[A-Za-z0-9._-]{1,128}$`; otherwise a
  UUID is generated.
- Incoming `X-Correlation-ID` is honoured under the same pattern; otherwise it defaults to
  the request ID.
- **Every response carries both `X-Request-ID` and `X-Correlation-ID` headers.** The request
  ID is also embedded in every error envelope's `request_id` and in structured logs
  (`http.request.completed`), enabling log/response correlation.
- The 500 handler additionally sets the `X-Request-ID` header explicitly.

Client usage (illustrative): `curl -H 'X-Correlation-ID: my-trace-1' …` and then match
`my-trace-1` in API logs.

## 5. Endpoints

Legend for roles: **read** = viewer/operator/approver/admin; **operate** = operator/admin;
**approve** = approver/admin; **none** = unauthenticated.

### 5.1 Health (3 operations, no auth)

| # | Method | Path | Purpose | Roles | Status codes |
|---|---|---|---|---|---|
| 1 | GET | `/health` | Service health at router root (alias of liveness) | none | 200 |
| 2 | GET | `/health/live` | Liveness probe | none | 200 |
| 3 | GET | `/health/ready` | Readiness with dependency checks | none | 200, 503 (degraded) |

- **Purpose:** sanitized health reporting; no dependency or secret details beyond check
  names. `/health/ready` checks `application` always, `database` when the URL is not
  in-memory SQLite, and `redis` when `AGENTIC_SRE_REDIS_URL` is set; any non-`ok` check
  flips the body to `status: "degraded"` and the response to **503**.
- **Request example:** none (no body, no params).
- **Response example for `/health/live` — observed 2026-12-28:**

```json
{"status":"ok","service":"agentic-sre-api","version":"0.1.0"}
```

- **Response example for `/health/ready` — observed 2026-12-28:**

```json
{"status":"ok","service":"agentic-sre-api","version":"0.1.0","checks":{"application":"ok","database":"ok","redis":"ok"}}
```

- **Validation rules:** none. Response model `HealthResponse`/`ReadinessResponse`
  (`status` is `ok|degraded`, `checks` values are `ok|unavailable`).
- **Source:** `src/agentic_sre/api/routes/health.py`, `src/agentic_sre/api/schemas/health.py`,
  `tests/api/test_health.py`.

### 5.2 Alerts

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 4 | POST | `/api/v1/alerts` | Ingest alert; idempotent per `uid`; creates one incident | operate | 201 |
| 5 | GET | `/api/v1/alerts` | List persisted alerts (newest first) | read | 200 |

**POST /api/v1/alerts** — request (**schema-derived** from `AlertCreate`):

```json
{
  "uid": "alert-demo-1",
  "source": "alertmanager",
  "status": "firing",
  "severity": "warning",
  "summary": "Pod CrashLoopBackOff on deployment web",
  "description": "restart count rising",
  "labels": {"scenario": "crashloopbackoff", "namespace": "agentic-sre-demo", "target": "web"}
}
```

- Validation (`extra="forbid"`): `summary` required, 3–2000 chars; `uid` ≤128; `source` ≤64
  (default `alertmanager`); `status` ≤32 (default `firing`); `severity` ≤16 (default
  `warning`); `description` ≤4000; `labels` is `dict[str, str]`.
- Status codes: **201** created/duplicate; **401/403** auth; **422** `validation_error`
  (missing/short `summary`, extra fields); empty summary after whitespace also → 422
  `validation_error` (`alert summary is required`).
- Response (**schema-derived** from `ingest_alert`; duplicate re-submission returns the
  original pair with `duplicate: true`):

```json
{
  "alert": {"id": 1, "uid": "alert-demo-1", "source": "alertmanager", "status": "firing",
    "severity": "warning", "summary": "Pod CrashLoopBackOff on deployment web",
    "description": "restart count rising", "labels": {"scenario": "crashloopbackoff"},
    "received_at": "2026-12-28T10:00:00+00:00", "resolved_at": null},
  "incident": {"id": 1, "incident_uid": "inc-…", "alert_uid": "alert-demo-1",
    "title": "Pod CrashLoopBackOff on deployment web", "description": "restart count rising",
    "severity": "warning", "status": "open", "scenario": "crashloopbackoff",
    "namespace": "agentic-sre-demo", "target_name": "web",
    "created_at": "…", "updated_at": "…", "resolved_at": null},
  "duplicate": false
}
```

Note: `summary`/`description`/labels are passed through secret redaction before persistence.

**GET /api/v1/alerts** — request: none. Response (**schema-derived**):

```json
{"items": [ { "alert fields as above" } ]}
```

Status codes: 200; 401; 403 (all read roles accepted).

### 5.3 Incidents and stage history

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 6 | GET | `/api/v1/incidents` | List incidents | read | 200 |
| 7 | GET | `/api/v1/incidents/{incident_id}` | Get one incident (numeric DB id) | read | 200 |
| 8 | GET | `/api/v1/incidents/{incident_id}/evidence` | Evidence list | read | 200 |
| 9 | POST | `/api/v1/incidents/{incident_id}/evidence` | Collect fresh evidence | operate | 201 |
| 10 | GET | `/api/v1/incidents/{incident_id}/investigations` | Investigation list | read | 200 |
| 11 | POST | `/api/v1/incidents/{incident_id}/investigate` | Run investigation agent | operate | 201 |
| 12 | GET | `/api/v1/incidents/{incident_id}/policy-decisions` | Policy decision list | read | 200 |
| 13 | POST | `/api/v1/incidents/{incident_id}/evaluate-policy` | Evaluate policy, propose plan | operate | 201 |
| 14 | GET | `/api/v1/incidents/{incident_id}/plans` | Plans for this incident | read | 200 |
| 15 | GET | `/api/v1/incidents/{incident_id}/executions` | Executions for this incident | read | 200 |
| 16 | GET | `/api/v1/incidents/{incident_id}/recovery-verifications` | Verifications for this incident | read | 200 |
| 17 | POST | `/api/v1/incidents/{incident_id}/verify-recovery` | Independent recovery verification | operate | 201 |

Common rules for `{incident_id}` (all of the above): path parameter is the **numeric**
incident id (not the `inc-…` UID); unknown id → **404** `not_found`
(`incident N was not found`). POST bodies below apply `extra="forbid"`.

**#9 POST …/evidence** — request: no body. Response (**schema-derived**):
`{"items": [ { "id":…, "evidence_uid":"ev-…", "incident_id":1, "source":"kubernetes",
"kind":"deployment", "resource_id":"web", "title":"…", "summary":"…", "data":{},
"collected_by":"local-operator", "collected_at":"…" } ]}`.
Status: 201; also 401/403/404.

**#11 POST …/investigate** — request: no body. Runs the LLM investigation with validated
fallback; with no local Ollama the result falls back deterministically (expected, observed
2026-12-28: `error_type: provider_unavailable`, hypothesis = deterministic baseline — see
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md)). Response (**schema-derived** from
`serialize_investigation`):

```json
{
  "id": 1, "incident_id": 1, "investigator": "local-operator", "status": "completed",
  "provider": "ollama", "model_name": "llama3.2:1b", "prompt_version": "…",
  "baseline_hypothesis": "…", "hypothesis": "…", "findings": {},
  "observations": [], "evidence_ids": ["ev-…"], "cited_evidence_ids": [],
  "confidence": 0.0, "success": true, "error_type": null,
  "output_serialized": {}, "latency_seconds": 0.0,
  "prompt_injection_detected": false, "created_at": "…"
}
```

Status: 201; 401/403/404.

**#13 POST …/evaluate-policy** — path is `evaluate-policy` (not `/policy`; wrong path →
404, observed 2026-12-28). Request (**schema-derived** from `PolicyEvaluationCreate`),
body optional:

```json
{"parameters": {"container": "app", "memory_limit": "256Mi"}}
```

Validation: `extra="forbid"`; `parameters` may be omitted entirely or `null`. When omitted,
parameters are derived from the scenario/evidence. Response (**schema-derived**):

```json
{
  "decision": {"id": 1, "decision_id": "dec-…", "incident_id": 1, "investigation_id": 1,
    "scenario": "crashloopbackoff", "risk_level": "medium",
    "outcome": "requires_approval", "requires_approval": true,
    "allowlisted_actions": ["restart_deployment"], "reasoning": "…",
    "policy_version": "…", "evidence_hash": "…", "created_at": "…"},
  "plan": {"id": 1, "plan_id": "plan-…", "decision_id": "dec-…", "incident_id": 1,
    "action": "restart_deployment", "namespace": "agentic-sre-demo", "target_name": "web",
    "target_uid": "uid-web", "parameters": {}, "risk_level": "medium",
    "policy_version": "…", "evidence_ids": [], "expected_outcome": "…",
    "rollback_note": "…", "plan_hash": "sha256:…", "status": "proposed",
    "created_at": "…", "expires_at": "…"}
}
```

`plan` is `null` when the policy outcome is `deny`. Status: 201; 401/403/404.

**#17 POST …/verify-recovery** — requires **both** `plan_id` and `execution_id`
(observed 2026-12-28). Request (**schema-derived** from `RecoveryVerificationCreate`):

```json
{"plan_id": "plan-…", "execution_id": "exec-…"}
```

Validation: `plan_id` required, 3–96 chars; `execution_id` ≤96 chars — the schema allows
omitting `execution_id`, but the service rejects it with **422** `validation_error`
(`execution_id is required for recovery verification`), so both are mandatory in practice.
Also **404** if the plan does not belong to the incident, or the execution does not belong
to the plan. Response (**schema-derived** from `serialize_verification`):

```json
{"id": 1, "verification_id": "ver-…", "incident_id": 1, "plan_id": "plan-…",
 "execution_id": "exec-…", "overall_status": "recovered", "checks": [],
 "verifier": "…", "notes": null, "verified_at": "…"}
```

`overall_status` ∈ `recovered | partially_recovered | not_recovered | verification_failed`;
a `recovered` result transitions the incident to `resolved`. Status: 201; 401/403/404/422.

### 5.4 Plans

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 18 | GET | `/api/v1/plans` | List all remediation plans | read | 200 |
| 19 | GET | `/api/v1/plans/{plan_id}` | Get plan by `plan_id` (`plan-…` UID) | read | 200 |
| 20 | POST | `/api/v1/plans/{plan_id}/approval-requests` | Request approval (TTL-bounded) | operate | 201 |

**#19/#18** — `{plan_id}` is the string plan UID (`plan-…`); unknown → **404** `not_found`.
Response for #19 is the serialized plan object shown in §5.3; #18 wraps it in `{"items": […]}`.

**#20** request (**schema-derived** from `ApprovalCreate`, body optional):

```json
{"ttl_seconds": 600}
```

Validation: `extra="forbid"`; `ttl_seconds` 1–86400 (default: `AGENTIC_SRE_APPROVAL_TTL_SECONDS`,
3600s). Status codes: **201**; **404** plan not found; **409** `plan_tampered` (stored hash
mismatch), `plan_expired`, `invalid_plan_state` (plan not in `proposed`/`approval_rejected`
— a second request while one is pending returns 409 `invalid_plan_state`, observed in
`tests/api/test_regressions.py`); **422** invalid `ttl_seconds`; 401/403.
Response (**schema-derived** from `serialize_approval`):

```json
{"id": 1, "approval_id": "apr-…", "plan_id": "plan-…", "decision_id": "dec-…",
 "plan_hash": "sha256:…", "incident_id": 1, "requested_by": "local-operator",
 "status": "pending", "approver": null, "approved_at": null, "comment": null,
 "expires_at": "…", "consumed_at": null, "created_at": "…"}
```

### 5.5 Approvals

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 21 | GET | `/api/v1/approvals` | List approvals (optional `incident_id` filter) | read | 200 |
| 22 | GET | `/api/v1/approvals/{approval_id}` | Get approval by `apr-…` UID | read | 200 |
| 23 | POST | `/api/v1/approvals/{approval_id}/decision` | Approve or reject | approve | 200 |

- `{approval_id}` is the **`apr-…` UID, not a numeric id** (observed 2026-12-28: numeric id
  → **404** `not_found`).
- #21 query parameter: `incident_id` (optional integer).

**#23** request (**schema-derived** from `ApprovalDecisionCreate`):

```json
{"decision": "approve", "comment": "looks safe, verified evidence"}
```

- Validation (`extra="forbid"`): `decision` **must be the literal `approve` or `reject`** —
  `approved`/`rejected` produce **422** `validation_error` with
  `details[].type = "literal_error"` (observed 2026-12-28); `comment` ≤2000 chars,
  optional.
- Status codes: **200** on success; **404** approval not found; **403** `self_approval_forbidden`
  (requester deciding own request) or role error (not approver/admin); **409**
  `approval_not_pending` (already decided), `approval_expired` (TTL passed; the row is
  transitioned to `expired`), `approval_plan_mismatch` (plan hash changed), 
  `plan_not_awaiting_approval`; **422** bad literal/extra fields; 401.
- Response (**schema-derived**, same shape as #20 with `status: "approved"` or
  `"rejected"`, `approver` set):

```json
{"id": 1, "approval_id": "apr-…", "plan_id": "plan-…", "status": "approved",
 "approver": "local-approver", "approved_at": "…", "comment": "…",
 "expires_at": "…", "consumed_at": null, "created_at": "…", "…": "…"}
```

### 5.6 Executions

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 24 | GET | `/api/v1/executions` | List executions (optional `incident_id` filter) | read | 200 |
| 25 | GET | `/api/v1/executions/{execution_id}` | Get execution by `exec-…` UID | read | 200 |
| 26 | POST | `/api/v1/executions` | Execute an approved plan | operate | 201 |

**#26** requires **both** `plan_id` and `approval_id` in the body (observed 2026-12-28;
both are mandatory in `ExecutionCreate`, so omitting either → 422 `validation_error` with
`details[].type = "missing"`). Request (**schema-derived**):

```json
{"plan_id": "plan-…", "approval_id": "apr-…", "idempotency_key": "demo-1"}
```

Validation (`extra="forbid"`): `plan_id` 3–96 chars, `approval_id` 3–96 chars (both
required); `idempotency_key` ≤128 chars, optional (defaults to `"{approval_id}:{plan_id}"`).

Status codes: **201**; **404** plan/approval not found; **403** `approval_not_approved`
(approval not in `approved` status) or `action_not_allowlisted`; **409**
`approval_plan_mismatch`, `plan_tampered`, `plan_expired`, `approval_expired`,
`approval_already_used` (single-use approval consumed — replay-safe), `plan_not_executable`,
`duplicate_execution` (same idempotency key); 401/403 role.
Response (**schema-derived** from `execute_plan`):

```json
{
  "execution": {"id": 1, "execution_id": "exec-…", "plan_id": "plan-…",
    "plan_hash": "sha256:…", "approval_id": "apr-…", "incident_id": 1,
    "action": "restart_deployment", "idempotency_key": "demo-1",
    "requested_by": "local-operator", "status": "succeeded",
    "started_at": "…", "completed_at": "…", "duration_ms": 12.5, "error": null,
    "result": {}, "created_at": "…"},
  "attempts": [{"id": 1, "execution_id": "exec-…", "attempt_number": 1,
    "status": "succeeded", "started_at": "…", "completed_at": "…",
    "duration_ms": 12.5, "error": null, "output": null}]
}
```

Execution safety model: the approval claim and in-flight execution row are committed
**before** the Kubernetes mutation, so concurrent duplicates lose at the database boundary
(source: `RemediationService.execute_plan` docstring and code).

### 5.7 Recovery verifications (read)

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 27 | GET | `/api/v1/recovery-verifications` | List verifications (optional `incident_id` filter) | read | 200 |

Response: `{"items": [ verification objects as in §5.3 #17 ]}` (schema-derived).

### 5.8 Audit

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 28 | GET | `/api/v1/audit` | List audit trail | read | 200 |
| 29 | GET | `/api/v1/audit/verify` | Verify SHA-256 hash chain | read | 200 |

**#28** query parameters (schema-derived from route signature):
`entity_type` (optional string), `entity_id` (optional string), `limit` (integer,
**1–1000, default 200** — values outside the range → 422). The service returns the **last**
`limit` events in insertion order (no offset pagination anywhere in this API — list
endpoints otherwise return the full collection).

Response (**schema-derived** from `serialize_audit`):

```json
{"items": [{"id": 1, "event_type": "execution.completed", "entity_type": "execution",
  "entity_id": "exec-…", "actor": "local-operator", "action": "restart_deployment",
  "outcome": "success", "details": {}, "prev_hash": "…", "event_hash": "…",
  "created_at": "…"}]}
```

**#29** response (**schema-derived**):

```json
{"valid": true, "event_count": 42, "first_invalid_id": null, "reason": null}
```

`valid: false` with `first_invalid_id`/`reason` indicates tampering or a broken chain — see
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) "Audit chain invalid". Status: 200; 401/403.

### 5.9 Dashboard data

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 30 | GET | `/api/v1/dashboard/overview` | Totals, status maps, audit chain, 25 recent incidents | read | 200 |
| 31 | GET | `/api/v1/dashboard/incidents/{incident_id}` | One incident with all stage lists | read | 200 |

Response for #30 (**schema-derived**):

```json
{
  "totals": {"alerts": 1, "incidents": 1, "evidence": 4, "investigations": 1,
    "policy_decisions": 1, "plans": 1, "approvals": 1, "executions": 1,
    "recovery_verifications": 1, "audit_events": 12},
  "incident_statuses": {"open": 0, "resolved": 1},
  "execution_statuses": {"succeeded": 1},
  "verification_statuses": {"recovered": 1},
  "audit_chain": {"valid": true, "event_count": 12, "first_invalid_id": null, "reason": null},
  "recent_incidents": [ { "incident fields…", "investigation": null|{…},
    "policy_decision": null|{…}, "plan": null|{…}, "approval": null|{…},
    "execution": null|{…}, "recovery_verification": null|{…} } ]
}
```

Response for #31 (**schema-derived**): `{"incident": {…}, "evidence": [...],
"investigations": [...], "policy_decisions": [...], "plans": [...], "approvals": [...],
"executions": [...], "recovery_verifications": [...]}`. Unknown incident → 404.

### 5.10 Metrics

| # | Method | Path | Purpose | Roles | Success |
|---|---|---|---|---|---|
| 32 | GET | `/metrics` | Prometheus metrics (text) | read | 200 |

- Response: `text/plain; version=0.0.4; charset=utf-8`, rendered from the in-process
  registry (`agentic_sre_*` counters/gauges/histograms plus HTTP request/duration metrics
  labelled by method/route/status).
- Request: none; **401** without a token, **403** for a caller with no read role.
- Source: `src/agentic_sre/api/routes/observability.py`, `src/agentic_sre/core/metrics.py`.

### 5.11 Dashboard HTML shell (not in OpenAPI schema)

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/dashboard` | none | Same-origin HTML shell; `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, CSP `default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'`. The page prompts for a bearer token (stored in sessionStorage) and fetches JSON from the API. Registered with `include_in_schema=False`, therefore absent from `/openapi.json`. |

## 6. Pagination and filtering summary

The API uses **filter + bounded limit**, not offset pagination:

| Endpoint | Query parameters |
|---|---|
| `GET /api/v1/approvals` | `incident_id` (int, optional) |
| `GET /api/v1/executions` | `incident_id` (int, optional) |
| `GET /api/v1/recovery-verifications` | `incident_id` (int, optional) |
| `GET /api/v1/audit` | `entity_type`, `entity_id` (strings, optional), `limit` (1–1000, default 200) |
| all other list endpoints | none — full collection under `{"items": [...]}` |

## 7. Quick validation-rule index

| Constraint | Endpoint(s) | Failure |
|---|---|---|
| `decision` ∈ {`approve`, `reject`} | POST `/approvals/{id}/decision` | 422 `validation_error`, `type: literal_error` (observed) |
| `summary` 3–2000 chars, required | POST `/alerts` | 422 |
| `ttl_seconds` 1–86400 | POST `/plans/{id}/approval-requests` | 422 |
| `plan_id` + `approval_id` both required (3–96 chars) | POST `/executions` | 422 `type: missing` (observed: both required) |
| `plan_id` required; `execution_id` required by service | POST `/incidents/{id}/verify-recovery` | 422 (observed: both required) |
| `extra="forbid"` on all bodies | every POST with a body | 422 with `type: extra_forbidden` |
| `limit` 1–1000 | GET `/api/v1/audit` | 422 |
| `{incident_id}` numeric; `{plan_id}`/`{approval_id}`/`{execution_id}` UID strings | all detail GETs and sub-resources | 404 `not_found` (observed: numeric approval id → 404) |
| `evaluate-policy` path (not `/policy`) | policy evaluation | 404 on wrong path (observed) |

## 8. Known API limitations (recorded, not implemented)

From [`DECISIONS.md`](DECISIONS.md) / [`SECURITY_MODEL.md`](SECURITY_MODEL.md): no rate
limiting (L-1); approval decision write not atomic in one path (W2, mitigated by the atomic
execution claim); self-approval check is username-equality only (W7); O(n) audit verify (W6);
no stuck-`running` execution reaper (W1); no incident state machine (W4). None of these are
implemented as of 2026-12-28.
