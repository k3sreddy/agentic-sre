"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from agentic_sre import __version__
from agentic_sre.api.auth import load_app_identities
from agentic_sre.api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from agentic_sre.api.routes import health, observability, workflow
from agentic_sre.core.config import Settings, get_settings
from agentic_sre.core.logging import configure_logging
from agentic_sre.execution.k8s import KubernetesGateway, LazyKubernetesGateway
from agentic_sre.llm.providers import LLMProvider, build_provider
from agentic_sre.persistence.db import Database
from agentic_sre.workflow.service import RemediationService, ServiceError

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize persistence and log application lifecycle events."""

    settings = getattr(app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("Application settings are not configured")
    db = getattr(app.state, "db", None)
    if not isinstance(db, Database):
        raise RuntimeError("Database is not configured")
    if settings.auto_create_schema:
        db.create_all()

    logger.info(
        "application.startup",
        service=settings.app_name,
        environment=settings.environment,
        version=__version__,
    )
    try:
        yield
    finally:
        logger.info("application.shutdown", service=settings.app_name)
        db.dispose()


def _is_loopback_host(host: str) -> bool:
    return host.strip().lower() in {"127.0.0.1", "localhost", "::1"}


def _request_id(request: Request) -> str | None:
    raw = getattr(request.state, "request_id", None)
    return raw if isinstance(raw, str) else None


def create_app(
    settings: Settings | None = None,
    *,
    database: Database | None = None,
    gateway: KubernetesGateway | None = None,
    provider: LLMProvider | None = None,
) -> FastAPI:
    """Create a configured FastAPI application instance.

    Optional ``database``, ``gateway`` and ``provider`` arguments allow tests and
    demonstrations to inject deterministic or cluster-scoped adapters.
    """

    resolved_settings = settings if settings is not None else get_settings()
    configure_logging(resolved_settings.log_level, json_logs=resolved_settings.log_json)

    docs_enabled = resolved_settings.docs_enabled
    app = FastAPI(
        title="Agentic SRE API",
        description="Autonomous Kubernetes investigation and controlled remediation platform.",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = resolved_settings
    app.state.db = database or Database(resolved_settings.database_url)
    app.state.gateway = gateway or LazyKubernetesGateway(
        kubeconfig_path=resolved_settings.kubeconfig_path,
        context=resolved_settings.kube_context,
        request_timeout=min(resolved_settings.execution_timeout_seconds, 30.0),
    )
    app.state.provider = provider or build_provider(
        resolved_settings.llm_provider, resolved_settings
    )
    app.state.service = RemediationService(
        app.state.db,
        resolved_settings,
        app.state.gateway,
        app.state.provider,
    )
    identities, auth_error = load_app_identities(
        resolved_settings.environment,
        resolved_settings.auth_tokens,
        resolved_settings.dev_tokens_enabled,
    )
    if (
        auth_error is None
        and resolved_settings.dev_tokens_enabled
        and not resolved_settings.auth_tokens.strip()
        and not resolved_settings.allow_dev_tokens_on_non_loopback
        and not _is_loopback_host(resolved_settings.api_host)
    ):
        auth_error = (
            "built-in development tokens require a loopback API host; set "
            "AGENTIC_SRE_AUTH_TOKENS or explicitly acknowledge with "
            "AGENTIC_SRE_ALLOW_DEV_TOKENS_ON_NON_LOOPBACK=true for a local demo"
        )
    app.state.identities = identities
    app.state.auth_config_error = auth_error
    if auth_error is not None:
        logger.error("authentication.configuration_error", detail=auth_error)

    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)
    app.include_router(workflow.router)
    app.include_router(observability.router)

    @app.exception_handler(ServiceError)
    async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": _request_id(request),
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {
            400: "bad_request",
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
            409: "conflict",
            422: "validation_error",
            503: "service_unavailable",
        }
        message = exc.detail if isinstance(exc.detail, str) else "request failed"
        headers = dict(exc.headers) if exc.headers else None
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": codes.get(exc.status_code, "http_error"),
                    "message": message,
                    "request_id": _request_id(request),
                }
            },
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors: list[dict[str, Any]] = [
            {
                "location": [str(part) for part in error.get("loc", [])],
                "message": str(error.get("msg", "invalid")),
                "type": str(error.get("type", "validation_error")),
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "request validation failed",
                    "details": errors,
                    "request_id": _request_id(request),
                }
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = _request_id(request)
        logger.error(
            "http.request.unhandled_exception",
            exc_info=(type(exc), exc, exc.__traceback__),
            exception_type=type(exc).__name__,
            request_id=request_id,
        )
        headers = {REQUEST_ID_HEADER: request_id} if request_id is not None else None
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected error occurred.",
                    "request_id": request_id,
                }
            },
            headers=headers,
        )

    return app
