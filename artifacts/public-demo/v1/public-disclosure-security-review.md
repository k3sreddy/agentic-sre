# Public-Disclosure / Security Review — Agentic SRE V1 LinkedIn Assets

**Reviewed:** 2026-12-29 · **Scope:** every file in `artifacts/public-demo/v1/`
(video, 3 PNGs, documents, `evidence/` transcripts)

## 1. Verdict

**APPROVED for public disclosure**, subject to the accepted identifiers in Section 4.
An automated pattern scan over every deliverable (text and binary `strings`) found **no**
credentials, tokens, personal usernames, private IP addresses, customer data or internal
hostnames after redaction.

## 2. Scanned patterns and result

| Pattern class | Examples searched | Result |
|---|---|---|
| Access tokens | `local-dev-*-token` | **0 hits** — rendered as `<dev-token>` / `<operator-token>` |
| Local username / home path | `kreddy`, `/Users/…` | **0 hits** — replaced with `<user>` / `<local-project-path>` |
| Passwords / secrets | dev passwords from environment docs | **0 hits** — never captured |
| Private / pod IPs | `10.244.*`, `172.16.*`, `192.168.*` | **0 hits** — only `127.0.0.1` (loopback) appears |
| Credential material | `kubeconfig`, key files | **0 hits** |
| Unrelated org identifiers | (none related to this project) | **0 hits** |
| Container / video metadata | `ffprobe format_tags` | only `isom` brand + `Lavf63.16.100` encoder — no GPS/comment/personal tags |

Scan method: `strings` over each PNG/MP4/MD and each `evidence/*.txt`, grep for the pattern
set above; one path leak found in `evidence/kind-demo-suite.txt` and fixed before approval.

## 3. Handling of sensitive material by design

- **Secret labels:** the demo alert deliberately includes `secret_token`; the platform
  redacts it to `[REDACTED]` at ingest and the video shows exactly that — a security
  property, not a leak.
- **Bearer tokens:** every rendered command line shows `<operator-token>` / `<dev-token>`.
  The real dashboard capture masks the token input (dot-masked field) and the hero's caption
  band overlays the dashboard header.
- **Dashboard screenshot:** contains only synthetic demo data (incident titles, statuses,
  UUIDs, timestamps) from this local run — no personal data, no customer data.
- **Video frames:** built only from redacted transcripts; no screen recording of the
  desktop, terminal scrollback, or browser chrome was used.

## 4. Accepted identifiers (deliberately public)

| Identifier | Why accepted |
|---|---|
| `github.com/k3sreddy/agentic-sre` | Required by the brief; public repository URL |
| `kind-agentic-sre`, `agentic-sre-demo` | Names of this project's own public demo cluster/namespace (already documented in the public repo) |
| `127.0.0.1` | Loopback address; reveals nothing about the host or network |
| Role identities `local-operator`, `local-approver` | Application RBAC roles, not personal accounts |
| Timestamps of the demo run | Non-sensitive; already present in the repo's docs |

## 5. Claims review (no misleading success claims)

- Real vs. fallback AI behaviour is labelled on screen in Scene 3; the fallback frame shows
  `success: false` / confidence 0.0 — no fabrication.
- The remediation frame shows genuine before/after cluster state (generation 46 → 47).
- The audit frame shows the value captured for that moment (66 events) with the capture
  context stated; later counts (70) are not silently substituted.
- Abridged JSON is marked `# abridged to key fields (values verbatim)` on screen, with
  unabridged outputs in `evidence/`.
- No music, no stock footage, no screenshots from unrelated applications.

## 6. Residual notes

- The video and PNGs contain the local demo date/time of execution (2026-12-29) — expected.
- `evidence/` transcripts reference the local API port `8001` and Compose ports — loopback
  demo ports only.
