from __future__ import annotations

import pytest

from agentic_sre.core.redaction import REDACTED, is_sensitive_key, redact_structure, redact_text


def test_sensitive_keys_are_detected_case_insensitively() -> None:
    for key in ("password", "DB_PASSWORD", "api_key", "Authorization", "secret_token", "cookie"):
        assert is_sensitive_key(key) is True
    for key in ("summary", "namespace", "target_name", "labels"):
        assert is_sensitive_key(key) is False


def test_redact_text_masks_bearer_tokens_and_key_value_secrets() -> None:
    bearer = redact_text("Authorization: Bearer abcdef123456")
    assert "abcdef123456" not in bearer
    assert REDACTED in bearer
    assert "hunter2" not in redact_text("password=hunter2 rest")
    assert "topsecret" not in redact_text("secret: topsecret")
    assert "xyz" not in redact_text("api_key: xyz")
    assert "plain text" in redact_text("plain text")


def test_redact_text_masks_known_credential_prefixes() -> None:
    for token in ("ghp_abcdefghijklmnop", "sk-abcdefghijklmnop", "AKIAABCDEFGHIJKLMNOP"):
        redacted = redact_text(f"value {token} end")
        assert token not in redacted
        assert REDACTED in redacted


def test_redact_structure_recurses_over_dicts_lists_and_strings() -> None:
    payload = {
        "password": "secret-value",
        "nested": {
            "token": "abc",
            "note": "Authorization: Bearer supersecret",
            "items": [{"api_key": "k"}, "password=leak", 42, None],
        },
    }
    redacted = redact_structure(payload)
    assert redacted["password"] == REDACTED
    assert redacted["nested"]["token"] == REDACTED
    assert "supersecret" not in redacted["nested"]["note"]
    assert redacted["nested"]["items"][0]["api_key"] == REDACTED
    assert "leak" not in redacted["nested"]["items"][1]
    assert redacted["nested"]["items"][2:] == [42, None]


def test_redact_structure_preserves_tuples_as_lists_and_scalars() -> None:
    assert redact_structure(("a", "b")) == ["a", "b"]
    assert redact_structure(7) == 7


def test_redaction_covers_quoted_json_and_camel_case_keys() -> None:
    payload = '{"password": "json-secret", "privateKey": "pem-secret", "accessKey": "ak-secret"}'
    redacted = redact_text(payload)
    for secret in ("json-secret", "pem-secret", "ak-secret"):
        assert secret not in redacted
    assert redacted.count(REDACTED) == 3
    for key in ("privateKey", "access_key", "clientSecret"):
        assert is_sensitive_key(key) is True


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("accessToken=abc123def456", "accessToken=[REDACTED]"),
        ("refreshToken=abc123def456", "refreshToken=[REDACTED]"),
        ("auth_token=abc123def456", "auth_token=[REDACTED]"),
        ("secret_token: abc123def456", "secret_token:[REDACTED]"),
        ("password=abc123def456", "password=[REDACTED]"),
        ("api_key=abc123def456", "api_key=[REDACTED]"),
        ("Bearer abc123def456", "Bearer [REDACTED]"),
    ],
)
def test_redact_text_masks_bare_compound_key_value_secrets(text: str, expected: str) -> None:
    """M-1 regression: compound key names must be redacted in bare key=value text."""
    redacted = redact_text(text)
    assert "abc123def456" not in redacted
    assert REDACTED in redacted
    assert redacted == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"accessToken": "abc123def456"}', '{"accessToken": "[REDACTED]"}'),
        ('{"refreshToken": "abc123def456"}', '{"refreshToken": "[REDACTED]"}'),
        ('{"auth_token": "abc123def456"}', '{"auth_token": "[REDACTED]"}'),
        ('{"password": "abc123def456"}', '{"password": "[REDACTED]"}'),
    ],
)
def test_redact_text_masks_quoted_json_compound_key_secrets(text: str, expected: str) -> None:
    """M-1 regression: compound key names must be redacted in quoted JSON text."""
    redacted = redact_text(text)
    assert "abc123def456" not in redacted
    assert REDACTED in redacted
    assert redacted == expected


def test_redact_text_preserves_plain_status_text() -> None:
    """M-1 regression: ordinary prose must not be mangled by widened patterns."""
    assert redact_text("the service status is healthy") == "the service status is healthy"


def test_redact_structure_redacts_compound_sensitive_keys() -> None:
    """M-1 regression: structured redaction must catch compound sensitive keys."""
    payload = {
        "accessToken": "abc123def456",
        "refreshToken": "abc123def456",
        "auth_token": "abc123def456",
        "secret_token": "abc123def456",
        "nested": {"headers": {"accessToken": "abc123def456"}},
        "status": "healthy",
        "namespace": "default",
    }
    redacted = redact_structure(payload)
    for key in ("accessToken", "refreshToken", "auth_token", "secret_token"):
        assert is_sensitive_key(key) is True
        assert redacted[key] == REDACTED
        assert "abc123def456" not in redacted[key]
    assert redacted["nested"]["headers"]["accessToken"] == REDACTED
    assert redacted["status"] == "healthy"
    assert redacted["namespace"] == "default"
