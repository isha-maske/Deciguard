"""Liveness and readiness endpoints.

Two endpoints, deliberately different:

* ``/health``  — liveness. Answers if the process is up. No dependencies, so
  it stays green even when Postgres is down. This is what a container
  orchestrator restarts on.
* ``/readyz``  — readiness. Answers only if the dependencies the app needs are
  reachable. In Step 1 there are none yet, so it reports ``checks: {}``;
  Step 2 adds the database check here.

Keeping them separate matters later: a failing database should take the app
out of rotation (readiness), not trigger a restart loop (liveness).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response, status

from deciguard import __version__
from deciguard.config import get_settings

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness — is the process up?")
async def health() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": "deciguard",
        "version": __version__,
        "env": settings.deciguard_env,
    }


@router.get("/readyz", summary="Readiness — are dependencies reachable?")
async def readyz(response: Response) -> dict[str, Any]:
    # Step 2 adds: checks["database"] = await ping_database()
    checks: dict[str, str] = {}

    ready = all(v == "ok" for v in checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {"ready": ready, "checks": checks}
