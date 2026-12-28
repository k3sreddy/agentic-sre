"""Secret redaction helpers used by structured logging and LLM prompt preparation."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "credential",
    "private_key",
    "privatekey",
    "access_key",
    "accesskey",
    "client_secret",
    "clientsecret",
    "cookie",
)

_KEY_NAMES = (
    r"password|passwd|secret|token|api[_-]?key|authorization|private[_-]?key|"
    r"access[_-]?key|client[_-]?secret"
)

_SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Authorization bearer values
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{4,}"),
    # Quoted JSON-style key/value pairs: "password": "value" or 'token': 'value'
    # The optional [\w-]* affixes allow compound keys (accessToken, auth_token,
    # secret_token) where the sensitive name is joined to other word characters.
    re.compile(
        r"(?i)([\"']?\b[\w-]*(?:" + _KEY_NAMES + r")[\w-]*[\"']?\s*[:=]\s*)(\"[^\"]*\"|'[^']*')"
    ),
    # key=value pairs for sensitive key names, including compound key names
    re.compile(r"(?i)\b[\w-]*(?:" + _KEY_NAMES + r")[\w-]*\s*[:=]\s*[^\s,;\"']+"),
    # Common credential prefixes
    re.compile(r"\b(ghp_[A-Za-z0-9]{10,}|sk-[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{12,})\b"),
)


def is_sensitive_key(key: str) -> bool:
    """Return True when a structured field name likely carries a secret."""

    lowered = key.lower()
    return any(fragment in lowered for fragment in _SENSITIVE_KEY_FRAGMENTS)


def redact_text(value: str) -> str:
    """Redact credential-like substrings from free-form text."""

    redacted = value
    for index, pattern in enumerate(_SENSITIVE_PATTERNS):
        if index == 1:
            redacted = pattern.sub(lambda match: f'{match.group(1)}"{REDACTED}"', redacted)
        else:
            redacted = pattern.sub(lambda match: _replace_match(match), redacted)
    return redacted


def _replace_match(match: re.Match[str]) -> str:
    text = match.group(0)
    if "=" in text or ":" in text:
        separator = "=" if "=" in text else ":"
        key = text.split(separator, 1)[0]
        return f"{key}{separator}{REDACTED}"
    parts = text.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return f"{parts[0]} {REDACTED}"
    return REDACTED


def redact_structure(value: Any) -> Any:
    """Recursively redact secrets from nested request/response data structures."""

    if isinstance(value, dict):
        return {
            key: REDACTED if is_sensitive_key(str(key)) else redact_structure(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_structure(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
