# Agent Workflow and OpenCode Configuration

This repository uses OpenCode's native Markdown agents and permissions (installed OpenCode
`v2.6.7`). Configuration lives in `.opencode/` and is project-local; no global OpenCode
configuration is required.

## Files

| File | Purpose |
|---|---|
| `.opencode/opencode.jsonc` | Selects `orchestrator` as `default_agent`, loads this document as persistent instructions, and holds the global guardrail permissions (egress tools denied, `.opencode/**` edits denied, `.env` and credential-path reads denied, `.env.example` allowed) that merge into every agent |
| `.opencode/agents/orchestrator.md` | Primary agent: phase control, delegation, integration and final acceptance |
| `.opencode/agents/architect.md` | Subagent: architecture, ADRs and general documentation |
| `.opencode/agents/python-engineer.md` | Subagent: Python application code and Python tooling |
| `.opencode/agents/kubernetes-engineer.md` | Subagent: Kubernetes manifests, Helm, RBAC and Terraform |
| `.opencode/agents/security-engineer.md` | Subagent: security model, threat model, policies and scan configs |
| `.opencode/agents/qa-engineer.md` | Subagent: tests and validation |

Subagents inherit the session model when no `model` is configured. Each specialized
subagent cannot launch further subagents and cannot ask interactive questions; it must
return findings or blockers to the orchestrator.

## Role and write-scope matrix

| Agent | Mode | Write scope | Other capabilities |
|---|---|---|---|
| `orchestrator` | `primary` | Project-wide integration edits, excluding `.git/**`, `.venv/**`, `.opencode/**` and `.env*` (`.env.example` allowed) | Delegates to the five named subagents; shell defaults to `ask`, with a short allowlist of validation commands and destructive commands denied |
| `architect` | `subagent` | `docs/**`, `README.md`; excludes security-owned docs | Read-only tools; no shell |
| `python-engineer` | `subagent` | `src/**`, `pyproject.toml`, `poetry.lock`, `poetry.toml`, `Makefile` | Poetry dependency commands and Ruff/mypy/pytest validation |
| `kubernetes-engineer` | `subagent` | `infrastructure/**` | Client-side render/lint commands only (`helm lint`, `helm template`, `kustomize build`, `kubeconform`, `yamllint`, `terraform fmt -check`); no `kubectl` or cluster mutation |
| `security-engineer` | `subagent` | `docs/SECURITY_MODEL.md`, `docs/THREAT_MODEL.md`, `docs/security/**`, `policies/**`, `security/**`, `.semgrep*`, `.gitleaks*`, `gitleaks*`, `.trivy*`, `trivy*` | Local scan commands only (`semgrep scan`, `gitleaks detect`, Trivy config/fs/image) |
| `qa-engineer` | `subagent` | `tests/**` | Ruff/mypy/pytest and `make check`/`make test` validation |

Guardrails that apply to every agent, merged from the global `permissions` block in
`.opencode/opencode.jsonc`:

- `.opencode/**` is human-maintained: edits are denied to all agents, including the orchestrator.
  Changing an agent's role, scope or guardrail is a manual human edit.
- Reads and edits of `.env` / `.env.*` are denied; `.env.example` is the only allowed env file.
- Egress and discovery tools that reach outside the repository — `webfetch`, `websearch` and
  `skill` — are denied.
- Sensitive credential paths are denied for reading: `*.pem`, `*.key`, `*id_rsa*`,
  `*kubeconfig*` and `**/.kube/**`.
- External-directory access is denied, `.git/**` is not readable, and specialized subagents have
  no arbitrary shell access. The orchestrator may launch only the five named agents above; it
  cannot launch built-in `general` or `explore` subagents.
- The orchestrator's shell allowlist names exact commands rather than wildcards. HTTP checks are
  limited to `curl -sS http://127.0.0.1:8000/health/live` and
  `curl -sS http://127.0.0.1:8000/health/ready`; any other `curl` invocation — including the
  `GET /health` alias — falls through to `ask` until the allowlist is extended.

## Delegation workflow

1. **Confirm phase gate.** The orchestrator reads `docs/PROJECT_STATUS.md` and
   `docs/IMPLEMENTATION_PLAN.md` and confirms the active phase and acceptance criteria.
2. **Plan and delegate.** Give each specialist a bounded task: goal, allowed files,
   constraints, acceptance criteria, required evidence and whether the task is review or
   implementation. Parallelize read-only reviews only; keep one writer per file area.
3. **Implement in scoped agents.**
   - Architecture/doc changes go to `architect`.
   - Application/tooling changes go to `python-engineer`.
   - Kubernetes/Helm/RBAC/Terraform manifests go to `kubernetes-engineer`.
   - Security docs and scan policies go to `security-engineer`.
   - Tests go to `qa-engineer`.
4. **Integrate and route fixes.** The orchestrator inspects each result. If a defect is
   in another owner's area, route it back to that subagent rather than silently patching
   across boundaries. Split cross-cutting work into sequenced tasks.
5. **Validate and accept.** QA runs the assigned checks; the orchestrator verifies actual
   command output before updating `docs/PROJECT_STATUS.md` and `docs/TEST_RESULTS.md`.
   Only observed evidence counts as completed work. Record new decisions in
   `docs/DECISIONS.md` or an ADR.
6. **Stop at the phase boundary.** Report completed scope, changed files, checks and
   limitations, then wait for the user before starting the next phase.

## Project rules carried into agent prompts

- Phase 1 is complete and verified; the independent acceptance gate is recorded in
  `docs/PHASE_ACCEPTANCE.md` and `docs/PHASE_1_ACCEPTANCE_REPORT.md`. Phase 2+ work must
  not start until the user authorizes it and that acceptance remains valid.
- No production access, production credentials or remote clusters.
- Never touch the existing unrelated kind cluster `ai-autonomy-demo`.
- No commits, pushes or remote changes unless explicitly requested by the user.
- No destructive commands, no global package installs; use the project `.venv`.
- Preserve unrelated user changes; never read `.env` values or commit secrets.
- Deterministic policy controls authorization and execution; LLM output never directly
  authorizes or performs remediation.

## Permission model

OpenCode evaluates permission rules in order for each resource; the last matching rule
wins. Global rules from `.opencode/opencode.jsonc` are applied first and the per-agent
frontmatter rules are merged on top, so a global deny (for example `edit ".opencode/**"`)
cannot be re-enabled by an agent file. Each specialized agent starts with a broad `edit`
deny and then allows only its own paths, which prevents accidental cross-role edits. Read
rules deny `.env` files, credential material, `.git` internals and external directories.

The orchestrator has project-wide edit access for integration (excluding `.opencode/**`,
`.git/**`, `.venv/**` and `.env*`), uses `ask` by default for any shell command that is
not on its explicit allowlist, and denies destructive operations such as `rm`, hard
reset/clean, force push, cluster deletion, volume deletion and Docker pruning.

Permissions are **tool guardrails, not an OS sandbox**. Shell commands execute with the
host user's filesystem and network authority, and allowed tools can be chained through
code or configuration. For hard multi-tenant isolation, use separate OS users,
containers or disposable workspaces with separate credentials. This configuration
reduces accidental cross-scope edits; it does not replace review, branch protection or
environment isolation.

**Residual risk (D4):** the allowlisted validation commands are not read-only in effect.
`pytest`, `make test` and `make check` import and execute repository code (including
`tests/` and `src/`), so a permitted validation command can run arbitrary code with the
host user's authority through a malicious or careless change to those files, and a
dependency could do the same at import time. The allowlist therefore bounds *which*
commands may run, not *what they are able to do*. Mitigations are review of code and test
diffs before validation, the project-local `.venv` only, no production credentials in the
environment, and keeping the guardrails as a last line of defence rather than the only
one. This risk is documented, accepted for local development, and should be revisited
before any shared or CI-hosted execution.

## Verification

OpenCode loads project configuration from `.opencode/opencode.jsonc` and discovers
agent Markdown files under `.opencode/agents/`. Confirm the loaded roles and effective
rules with:

```bash
opencode debug agents
```

The output should list `orchestrator` as the primary agent and the five subagents, each
showing the global rules from `.opencode/opencode.jsonc` merged with its own frontmatter
rules (egress tools denied, `.opencode/**` edits denied, `.env` reads/edits denied,
credential-path reads denied, `.env.example` allowed).

`docs/AGENT_WORKFLOW.md` is also loaded as persistent project instructions for sessions
in this repository. `.opencode/**` changes are human-maintained because agents are denied
edits there: a human makes the change, updates this document in the same edit, and re-runs
the debug check to confirm the merged rules.
