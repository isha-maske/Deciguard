"""Connection pool.

Shared infrastructure, not a plane. Holding the pool here keeps the plane
packages free of connection management; what the architecture constrains is
*which module may run which query*, not who may hold a socket.

The pool lives on ``app.state``, not in a module-level global. An asyncpg pool
is bound to the event loop that created it, so a global pool is reused across
loops and fails in confusing ways — the test suite caught exactly that. Tying
it to the application instance means a fresh app gets a fresh pool, which is
also what makes ``create_app()`` safe to call per test.

The pool is opened lazily on first use rather than at startup, so the process
still starts and ``/health`` still answers when Postgres is down. ``/readyz``
is what reports that.
"""

from __future__ import annotations

from typing import Any

import asyncpg
from fastapi import FastAPI

from deciguard.config import get_settings


def _asyncpg_dsn(url: str) -> str:
    """asyncpg wants a plain postgresql:// DSN, not a SQLAlchemy driver URL."""
    return url.replace("postgresql+asyncpg://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    )


async def get_pool(app: FastAPI) -> asyncpg.Pool:
    pool: asyncpg.Pool | None = getattr(app.state, "pool", None)
    if pool is None:
        pool = await asyncpg.create_pool(
            _asyncpg_dsn(get_settings().database_url),
            min_size=1,
            max_size=10,
        )
        app.state.pool = pool
    return pool


async def close_pool(app: FastAPI) -> None:
    pool: asyncpg.Pool | None = getattr(app.state, "pool", None)
    if pool is not None:
        await pool.close()
        app.state.pool = None


async def ping(app: FastAPI) -> tuple[bool, str]:
    """Readiness probe. Returns (ok, detail) and never raises."""
    try:
        pool = await get_pool(app)
        async with pool.acquire() as conn:
            value: Any = await conn.fetchval("SELECT 1")
        return (value == 1, "ok" if value == 1 else "unexpected response")
    except Exception as exc:  # a probe reports failure; it does not raise it
        return (False, f"{type(exc).__name__}: {exc}")
