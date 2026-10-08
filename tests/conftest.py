"""Shared fixtures.

Database tests need a live Postgres with migrations applied. They are marked
``db`` and skip loudly when one is not reachable — never silently, because a
test that quietly does not run is worse than no test. CI always provides one,
so these never skip there.

    make test      # everything, db tests skip if no database
    make test-db   # start a database first, then run everything
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient

from deciguard.main import create_app

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/deciguard"
)


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """An HTTP client wired straight to the app — no network, no live server."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    """A superuser connection to the migrated database.

    Each test runs inside a transaction that is rolled back afterwards, so
    tests never see each other's rows and order does not matter.
    """
    try:
        connection = await asyncpg.connect(DATABASE_URL.replace("+psycopg", ""))
    except Exception as exc:
        pytest.skip(
            f"No database at {DATABASE_URL} ({type(exc).__name__}). "
            "Run `make test-db`, or `docker compose up -d postgres migrate`."
        )

    tx = connection.transaction()
    await tx.start()
    try:
        yield connection
    finally:
        await tx.rollback()
        await connection.close()
