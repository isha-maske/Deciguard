"""Step 1's acceptance test: the app runs and answers.

Small, but it is the base every later step stands on — if this breaks, nothing
above it can be trusted.
"""

from __future__ import annotations

from httpx import AsyncClient


async def test_health_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "deciguard"
    assert "version" in body


async def test_readyz_reports_checks(client: AsyncClient) -> None:
    """Readiness is separate from liveness and reports what it checked.

    Step 1 has no dependencies, so the check set is empty and the app is
    ready. Step 2 adds the database here and this test grows with it.
    """
    response = await client.get("/readyz")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert body["checks"] == {}
