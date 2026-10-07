"""Application factory.

``create_app()`` rather than a module-level ``app`` so tests can build a fresh
instance without importing global state, and so Step 5 can inject a different
identity provider without rewriting startup.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from deciguard import __version__
from deciguard.config import get_settings
from deciguard.health import router as health_router


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)

    app = FastAPI(
        title="DeciGuard",
        version=__version__,
        summary="Decision capture with write-time binding and a single read gate",
    )
    app.include_router(health_router)
    return app


app = create_app()
