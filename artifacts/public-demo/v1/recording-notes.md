# Agentic SRE V1 — Recording Notes

**Date:** 2026-12-29 · **Executor:** Orchestrator session (local machine, macOS)
**Scope:** local only — no cloud, no remote clusters, no production systems. The unrelated
kind clusters `ai-autonomy-demo` (and any others) were never touched; only `kind-agentic-sre`
was used. No Docker volumes were deleted; no Git commits or pushes were made for this task.

---

## 1. Environment brought up for the recording

```bash
# Compose stack (PostgreSQL 55432, Redis 56379, API 8000) + later Ollama profile
docker compose up -d
docker compose --profile ollama up -d ollama          # after the fallback path was captured

# Host demo API on 8001, bound to the isolated kind context (documented walkthrough setup)
AGENTIC_SRE_API_PORT=8001 \
AGENTIC_SRE_DATABASE_URL="postgresql+psycopg://agentic_sre:agentic_sre_local_dev@127.0.0.1:55432/agentic_sre" \
AGENTIC_SRE_REDIS_URL="redis://127.0.0.1:56379/0" \
AGENTIC_SRE_AUTO_CREATE_SCHEMA=false \
AGENTIC_SRE_KUBE_CONTEXT=kind-agentic-sre \
AGENTIC_SRE_LLM_PROVIDER=ollama AGENTIC_SRE_OLLAMA_BASE_URL=http://127.0.0.1:11434 \
AGENTIC_SRE_LLM_TIMEOUT_SECONDS=300 AGENTIC_SRE_LLM_MAX_RETRIES=0 AGENTIC_SRE_OLLAMA_NUM_THREADS=2 \
AGENTIC_SRE_ENVIRONMENT=development \
nohup .venv/bin/python -m agentic_sre.api.main > api-8001.log 2>&1 &
```

Cluster state (observed): `web` 1/1 Running, `crash-demo` 0/1 CrashLoopBackOff (genuine
synthetic failure), in-cluster API 1/1.

## 2. Executed scenarios (all observed, 2026-12-29)

| Step | Endpoint / command | Observed result |
|---|---|---|
| Alert ingestion | `POST /api/v1/alerts` (uid `public-demo-crashloop-001`) | alert firing, incident **#10** created, `secret_token` → `[REDACTED]` |
| Evidence | `POST /api/v1/incidents/10/evidence` | 3 items: `alert_metadata`, `deployment`, `pods` from the live cluster |
| Investigation (fallback) | `POST /api/v1/incidents/10/investigate` with Ollama **down** | `success: false`, `error_type: provider_unavailable`, confidence 0.0, deterministic baseline retained |
| Investigation (real) | `POST /api/v1/incidents/11/investigate` with Ollama **up**, warm model | `provider: ollama`, `success: true`, confidence **0.9**, `cited_evidence_ids` 3/3, `latency_seconds: 12.529`, wall-clock 12 s |
| Policy | `POST /api/v1/incidents/10/evaluate-policy` | `outcome: requires_approval`, allowlist `[restart_deployment, update_resource_limits]`, evidence hash `a5e16370…`, plan `plan-ed5aabb03108` (hash `3fda8b9c…`) |
| Approval | `POST …/approval-requests`, then decisions | approval `apr-5fa33dbef357` pending → **operator: `forbidden` (role required: approver, admin)** → **approver: approved** |
| Execution | `POST /api/v1/executions` | `exec-282ed981f350` `succeeded`, 22.0 ms, idempotency key `apr-5fa33dbef357:plan-ed5aabb03108`, generation 46 → 47; `kubectl` before/after confirms new pod `web-c4d545bbb-rqltd` |
| Recovery | `POST /api/v1/incidents/10/verify-recovery` | `overall_status: recovered`; 4 applicable checks recovered, `pvc_capacity` `applicable: false` |
| Audit | `GET /api/v1/audit/verify` | `valid: true`, `event_count: 66` at capture time (70 after the suite run) |
| Lifecycle | `GET /api/v1/incidents/10` | `status: resolved`, `resolved_at: 2026-12-29T03:45:12Z` |

**Full E2E suite:** `bash scripts/run_kind_demo.sh` → exit 0, **13/13 scenarios passed**
(positive happy path against the real kind cluster + 12 negative scenarios).

## 3. Asset production pipeline

1. **Transcripts:** each stage's command + output captured verbatim to `evidence/`
   (credential-redacted copies of the working transcripts).
2. **Slides:** `build_slides.py` embeds the transcripts into eight 1920×1080 HTML scenes
   (credential/PII redaction only; JSON values re-emitted unchanged, long responses abridged
   with an on-screen marker).
3. **Rendering:** headless Chrome (`--window-size=1920,1080 --screenshot`), one isolated
   profile per scene.
4. **Overflow QA:** Chrome DevTools check that every `pre`/note/footer has
   `scrollHeight ≤ clientHeight` and the page is exactly 1920×1080 — all 8 scenes pass.
5. **Video:** each scene encoded as an exact-duration segment (`-loop 1 -t <s>`, 30 fps,
   H.264 CRF 18) and concatenated (hard cuts, **no audio**, no animations):
   7 + 11 + 13 + 11 + 11 + 10 + 9 + 8 = **80.000 s**.
6. **Frame verification:** one frame sampled mid-scene and PSNR-matched against all eight
   source PNGs — each sample matched its expected scene (41–44 dB).
7. **Screenshots:** the hero embeds a real dashboard capture taken via Chrome DevTools
   Protocol against the live API (`/dashboard`, 11 incident rows rendered, token masked);
   the workflow diagram was hand-built to mirror the implemented stages only.

## 4. Tools observed on this machine

ffmpeg 9.1 · Google Chrome (headless) · kind · kubectl · Docker Compose · project `.venv`
(Python 3.14, `websockets` for CDP). No global packages installed; `dot`/`mmdc` unavailable
locally, so the workflow diagram was authored as HTML/CSS instead of Graphviz/Mermaid.

## 5. Limitations (stated, not hidden)

- **CPU-only Ollama latency:** a cold investigation hit the default 20 s LLM budget and was
  honestly recorded as `provider_timeout`/confidence 0.0; the API was then restarted with the
  documented local budget (`AGENTIC_SRE_LLM_TIMEOUT_SECONDS=300`, same value the Compose file
  sets) and the warm-model run succeeded in 12.5 s. Both outcomes appear in `evidence/`.
- **Abridged frames:** Scenes 2, 3, 4, 5 and 7 show key fields of long responses (marked
  on-screen); unabridged outputs are in `evidence/`.
- **Audit counts differ by capture time:** 66 events when Scene 7 was captured, 70 after the
  13-scenario suite ran. The frame shows the value captured for that frame (66) and the note
  says so.
- **Metrics describe the local demo:** node-exporter/container metrics were not part of this
  recording; the demo focuses on the incident lifecycle.
- **`docs/demo-results.json` and `demo-data/*.db` were rewritten** by executing
  `scripts/run_kind_demo.sh` (designed behaviour of the demo suite) — left uncommitted per
  the no-commit instruction.
- **No background music:** no audio track at all (licensing-safe default).
