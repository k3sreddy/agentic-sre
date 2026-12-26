"""Response models for health endpoints."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    """Liveness response containing no dependency or secret information."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ok"] = "ok"
    service: str
    version: str


class ReadinessResponse(HealthResponse):
    """Readiness response with per-check outcomes.

    Phase 1 has no downstream dependencies. Database and cache checks will extend
    ``checks`` when those integrations are introduced.
    """

    checks: dict[str, Literal["ok"]]
