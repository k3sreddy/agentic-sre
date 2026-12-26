"""Console entrypoint for the Agentic SRE API."""

from __future__ import annotations

import uvicorn

from agentic_sre.api.app import create_app
from agentic_sre.core.config import get_settings

settings = get_settings()
app = create_app(settings)


def run() -> None:
    """Start the API server using environment-configured host and port."""

    uvicorn.run(
        app,
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    run()
