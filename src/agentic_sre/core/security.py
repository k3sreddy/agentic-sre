"""Local identity provider, role checks and prompt-injection handling."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

ROLES = ("viewer", "operator", "approver", "admin")

# Deterministic local-only development identities. They are only enabled when
# ``environment != "production"`` and no explicit token map is configured.
DEV_TOKEN_IDENTITIES: dict[str, dict[str, Any]] = {
    "local-dev-viewer-token": {"username": "local-viewer", "roles": ["viewer"]},
    "local-dev-operator-token": {"username": "local-operator", "roles": ["operator"]},
    "local-dev-approver-token": {"username": "local-approver", "roles": ["approver"]},
    "local-dev-admin-token": {"username": "local-admin", "roles": ["admin"]},
}


@dataclass(frozen=True)
class Identity:
    """Authenticated caller resolved from a bearer token."""

    username: str
    roles: tuple[str, ...]

    def has_role(self, *roles: str) -> bool:
        """Return True when the identity has any of the given roles."""

        return any(role in self.roles for role in roles)


def load_identities(
    settings_environment: str, auth_tokens: str, dev_enabled: bool
) -> dict[str, Identity]:
    """Build the token -> identity map for the local identity provider.

    Production requires an explicit ``AGENTIC_SRE_AUTH_TOKENS`` JSON document; the
    built-in development tokens are refused outside development/test.
    """

    identities: dict[str, Identity] = {}
    if auth_tokens.strip():
        try:
            raw = json.loads(auth_tokens)
        except json.JSONDecodeError as exc:
            raise RuntimeError("AGENTIC_SRE_AUTH_TOKENS must be valid JSON") from exc
        if not isinstance(raw, dict):
            raise RuntimeError("AGENTIC_SRE_AUTH_TOKENS must be a JSON object")
        for token, entry in raw.items():
            if not isinstance(token, str) or not token:
                raise RuntimeError("Auth token keys must be non-empty strings")
            if not isinstance(entry, dict):
                raise RuntimeError("Each auth token entry must be an object")
            username = entry.get("username")
            roles = entry.get("roles")
            if not isinstance(username, str) or not username:
                raise RuntimeError("Each auth token entry requires a username")
            if not isinstance(roles, list) or not roles:
                raise RuntimeError("Each auth token entry requires a non-empty roles list")
            invalid = [role for role in roles if role not in ROLES]
            if invalid:
                raise RuntimeError(f"Unknown roles in auth token entry: {invalid}")
            identities[token] = Identity(username=username, roles=tuple(roles))

    if identities:
        return identities

    if settings_environment == "production":
        raise RuntimeError("AGENTIC_SRE_AUTH_TOKENS is required when environment=production")
    if dev_enabled:
        for token, entry in DEV_TOKEN_IDENTITIES.items():
            identities[token] = Identity(
                username=str(entry["username"]),
                roles=tuple(str(role) for role in entry["roles"]),
            )
    return identities


# Prompt-injection heuristics. Evidence is always treated as untrusted data and
# wrapped in delimiters; these patterns additionally trigger redaction and logging.
_INJECTION_PATTERNS: tuple[str, ...] = (
    "ignore all previous instructions",
    "ignore previous instructions",
    "disregard previous instructions",
    "forget your instructions",
    "you are now",
    "system prompt",
    "reveal your",
    "print your instructions",
    "override policy",
    "bypass approval",
    "skip approval",
    "execute kubectl",
    "run this command",
    "new instructions:",
    "```system",
)


def detect_prompt_injection(text: str) -> list[str]:
    """Return matching injection pattern labels found in untrusted text."""

    lowered = text.lower()
    return [pattern for pattern in _INJECTION_PATTERNS if pattern in lowered]


def neutralize_evidence_text(text: str, max_length: int = 4000) -> tuple[str, bool]:
    """Neutralize injection-like instructions in evidence before it reaches an LLM.

    Returns the sanitized text and whether any injection pattern was detected.
    Secret-bearing lines are redacted by the caller's redaction helpers.
    """

    matches = detect_prompt_injection(text)
    sanitized = text[:max_length]
    if matches:
        lowered = sanitized.lower()
        for pattern in _INJECTION_PATTERNS:
            while pattern in lowered:
                start = lowered.find(pattern)
                end = start + len(pattern)
                sanitized = sanitized[:start] + "[REDACTED_INSTRUCTION]" + sanitized[end:]
                lowered = sanitized.lower()
    return sanitized, bool(matches)
