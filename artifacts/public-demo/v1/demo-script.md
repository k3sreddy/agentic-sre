# Agentic SRE V1 — LinkedIn Demo Script

**Video:** `agentic-sre-v1-linkedin-demo.mp4` · **Duration:** 80.000 s · **Format:** 1920×1080, 16:9, 30 fps, H.264, no audio
**Recorded:** 2026-12-29 · **Executed against:** local Docker Compose stack + isolated kind cluster `kind-agentic-sre`

> Every terminal frame in the video is rendered from **verbatim captured command output**
> (see `evidence/` for the redacted transcripts). No output was invented. Long JSON responses
> are abridged to key fields with an on-screen `# abridged to key fields (values verbatim)`
> marker; full outputs are preserved in `evidence/`.

---

## Scene-by-scene script

| # | Time | Title (on screen) | What the viewer sees | On-screen caption |
|---|------|-------------------|----------------------|-------------------|
| 1 | 0:00–0:07 | **Agentic SRE V1 — Autonomous Infrastructure Operations Platform** | Central message + pipeline overview + local-only scope statement | Alert → Incident → Evidence → AI → Policy → Approval → Remediation → Recovery → Audit |
| 2 | 0:07–0:18 | **Incident detection** | Left: `kubectl get pods` showing a genuine `CrashLoopBackOff` on the kind cluster. Right: alert POST to the API → incident #10 created, `secret_token` shown as `[REDACTED]` | Synthetic PodCrashLoopBackOff alert → incident #10 created; secret labels redacted on ingest |
| 3 | 0:18–0:31 | **Evidence & AI investigation** | Left: 3 evidence items collected live (alert metadata, Deployment, Pods) + honest note about the deterministic fallback (`provider_unavailable`, confidence 0.0). Right: **real** Ollama inference — `provider: ollama`, `success: true`, confidence 0.9, 3/3 citations, 12.5 s | Evidence is collected first; the AI hypothesis must cite it — invalid citations are rejected |
| 4 | 0:31–0:42 | **Governance** | Left: deterministic policy → `requires_approval`, allowlisted actions, evidence hash. Right: approval requested → **operator denied (RBAC forbidden)** → **approver approved** (four-eyes) | Policy outcome requires_approval; the operator who requested it cannot approve it (RBAC 403) |
| 5 | 0:42–0:53 | **Kubernetes remediation** | Left: `kubectl` before (generation 46) + execution response (`succeeded`, idempotency key = approval:plan, 22 ms). Right: `kubectl` after (generation 47, new pod) | Execution succeeded in 22 ms with idempotency key = approval:plan; nothing else is executable |
| 6 | 0:53–1:03 | **Recovery verification** | Independent `verify-recovery` response: `overall_status: recovered`, all 5 checks with per-check detail (PVC correctly `applicable: false`) | Incident #10 moves to resolved only after independent checks pass |
| 7 | 1:03–1:12 | **Audit trail** | `audit/verify` → `valid: true` (66 events at capture time), dashboard totals with `audit_chain.valid: true`, incident #10 lifecycle (`resolved`) | Every action — alert, approval, execution, verification — is in the chain |
| 8 | 1:12–1:20 | **Closing** | Five-line closing message + GitHub URL | AI investigates · Policy governs · Humans approve · Infrastructure recovers · Auditable |

## Narration (optional voice-over, 80 s)

1. **(0:00)** "Agentic SRE V1 — an autonomous infrastructure operations platform. AI investigates and recommends; deterministic policy and human approval govern privileged execution."
2. **(0:07)** "A real crash-looping pod on an isolated local cluster raises a synthetic alert. The API ingests it and creates an incident — redacting secret labels on the way in."
3. **(0:18)** "Evidence is collected from the live cluster first. With the local model down, the platform falls back to a deterministic baseline — labelled, confidence zero, never passed off as AI. With Ollama up, a real inference cites three of three evidence items."
4. **(0:31)** "Deterministic policy returns requires_approval with an allowlist. The operator who requested the change cannot approve it — RBAC denies them — and a second human, the approver, signs off."
5. **(0:42)** "Only then does the allowlisted action run: the deployment generation moves 46 to 47, confirmed independently with kubectl."
6. **(0:53)** "Recovery is not self-reported — the platform re-queries the cluster and only resolves the incident when every applicable check passes."
7. **(1:03)** "Every transition lands in a hash-chained audit log, and the chain verifies: valid, with no broken links."
8. **(1:12)** "AI investigates. Policy governs. Humans approve. Infrastructure recovers. Every action is auditable."

## Honest distinctions shown on screen

- **Real AI inference vs. deterministic fallback:** Scene 3 shows both, explicitly labelled.
  The fallback occurred because Ollama was down (`provider_unavailable`, confidence 0.0); the
  real inference occurred after the Ollama Compose profile was started (confidence 0.9,
  latency 12.529 s, `prompt_injection_detected: false`).
- **Deterministic governance:** Scene 4 shows the policy engine's own `requires_approval`
  output and the RBAC 403 — no AI output grants authority anywhere in the flow.
- **Genuine mutation:** Scene 5 shows before/after `kubectl` state; the generation change was
  produced by the platform's execution engine, not scripted.
