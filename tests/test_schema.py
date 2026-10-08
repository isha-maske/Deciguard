"""Step 2's acceptance tests: the migration builds the schema, and the five
application roles exist with the authority the team agreed.
"""

from __future__ import annotations

import asyncpg
import pytest

pytestmark = pytest.mark.db

EXPECTED_TABLES = {
    "principals",
    "projects",
    "roles",
    "principal_roles",
    "agents",
    "authority_registry",
    "grants",
    "ledger",
    "decisions",
    "field_sensitivity",
    "alternatives",
    "evidence_spans",
    "access_log",
}

# What a person IS. These are DeciGuard roles, not PostgreSQL roles.
EXPECTED_AUTHORITY = {
    "client": "local",
    "developer": "module",
    "marketing_head": "service",
    "admin": "architecture",
    "manager": "contractual",
}


async def test_migration_creates_every_table(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    present = {r["tablename"] for r in rows}
    missing = EXPECTED_TABLES - present
    assert not missing, f"migration did not create: {sorted(missing)}"


async def test_the_five_application_roles_are_seeded(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch("SELECT role_id FROM roles")
    assert {r["role_id"] for r in rows} == set(EXPECTED_AUTHORITY)


async def test_each_role_has_the_agreed_write_authority(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        """
        SELECT role_id, max_blast_radius::text AS radius
        FROM authority_registry
        WHERE effective_to IS NULL
        """
    )
    assert {r["role_id"]: r["radius"] for r in rows} == EXPECTED_AUTHORITY


async def test_blast_radius_ladder_compares_in_the_right_order(
    conn: asyncpg.Connection,
) -> None:
    """The enum's declaration order IS the ladder, so the authority check is
    one operator rather than a lookup table."""
    assert await conn.fetchval("SELECT 'local'::blast_radius < 'module'::blast_radius")
    assert await conn.fetchval("SELECT 'service'::blast_radius < 'architecture'::blast_radius")
    assert await conn.fetchval("SELECT 'architecture'::blast_radius < 'contractual'::blast_radius")
    assert not await conn.fetchval("SELECT 'contractual'::blast_radius < 'module'::blast_radius")
