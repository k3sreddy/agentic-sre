"""Bearer-token authentication and role-based authorization dependencies."""

from __future__ import annotations

import hmac
from collections.abc import Callable

from fastapi import Header, HTTPException, Request, status

from agentic_sre.core.security import Identity, load_identities


def load_app_identities(
    settings_environment: str, auth_tokens: str, dev_enabled: bool
) -> tuple[dict[str, Identity], str | None]:
    """Load identities, deferring configuration errors until auth is attempted."""

    try:
        identities = load_identities(settings_environment, auth_tokens, dev_enabled)
        return identities, None
    except RuntimeError as exc:
        return {}, str(exc)


def _identities_from(request: Request) -> tuple[dict[str, Identity], str | None]:
    identities = getattr(request.app.state, "identities", None)
    if not isinstance(identities, dict):
        identities = {}
    error = getattr(request.app.state, "auth_config_error", None)
    return identities, error if isinstance(error, str) else None


def get_current_identity(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> Identity:
    """Resolve the caller identity from a Bearer token; raise 401/503 otherwise."""

    identities, config_error = _identities_from(request)
    if config_error is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="authentication is not configured",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization.split(" ", 1)[1].strip()
    identity = next(
        (
            candidate
            for known_token, candidate in identities.items()
            if hmac.compare_digest(token, known_token)
        ),
        None,
    )
    if identity is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return identity


def require_roles(*roles: str) -> Callable[..., Identity]:
    """Return a dependency that requires the caller to hold one of ``roles``."""

    def dependency(
        request: Request, authorization: str | None = Header(default=None, alias="Authorization")
    ) -> Identity:
        identity = get_current_identity(request, authorization)
        if roles and not identity.has_role(*roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"role required: one of {', '.join(roles)}",
            )
        return identity

    return dependency
