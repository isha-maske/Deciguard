"""Authority Registry: role -> maximum blast radius, temporally versioned.

A grant says "in this team, role R may sign decisions up to blast radius N,
from valid_from until valid_to (open-ended when NULL)". Grants are never edited
in place: changing authority closes the open grant and opens a new one, so the
authority a signer held at signing time can always be recovered.

The Authority Evaluator is ADVISORY. It returns a verdict that is stored with
the decision; it never blocks a signature (blocking would give people a reason
to bypass the system).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]


@dataclass(frozen=True)
class AuthorityGrant:
    role_key: str
    max_blast_radius: int
    valid_from: datetime
    valid_to: datetime | None = None

    def active_at(self, at: datetime) -> bool:
        if at < self.valid_from:
            return False
        return self.valid_to is None or at < self.valid_to


@dataclass(frozen=True)
class AuthorityVerdict:
    """Result of comparing a declared blast radius with the signer's authority."""

    flagged: bool
    reason: str  # "ok" | "exceeds_authority" | "no_authority_grant"
    declared_blast_radius: int
    max_blast_radius: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "flagged": self.flagged,
            "reason": self.reason,
            "declared_blast_radius": self.declared_blast_radius,
            "max_blast_radius": self.max_blast_radius,
        }


def grant_active_at(grants: Iterable[AuthorityGrant], at: datetime) -> AuthorityGrant | None:
    """Pure helper: the grant active at ``at`` (latest valid_from wins on overlap)."""
    active = [g for g in grants if g.active_at(at)]
    return max(active, key=lambda g: g.valid_from) if active else None


def evaluate_authority(
    declared_blast_radius: int, grant: AuthorityGrant | None
) -> AuthorityVerdict:
    """Advisory comparison. Never raises, never blocks."""
    if grant is None:
        return AuthorityVerdict(True, "no_authority_grant", declared_blast_radius, None)
    if declared_blast_radius > grant.max_blast_radius:
        return AuthorityVerdict(
            True, "exceeds_authority", declared_blast_radius, grant.max_blast_radius
        )
    return AuthorityVerdict(False, "ok", declared_blast_radius, grant.max_blast_radius)


async def get_authority(
    conn: asyncpg.Connection, *, team_id: UUID, role_key: str, at: datetime
) -> AuthorityGrant | None:
    """Authority that ``role_key`` held in ``team_id`` at time ``at``."""
    row = await conn.fetchrow(
        """
        SELECT role_key, max_blast_radius, valid_from, valid_to
        FROM authority_grants
        WHERE team_id = $1 AND role_key = $2
          AND valid_from <= $3
          AND (valid_to IS NULL OR valid_to > $3)
        ORDER BY valid_from DESC
        LIMIT 1
        """,
        team_id,
        role_key,
        at,
    )
    return AuthorityGrant(**dict(row)) if row else None


async def set_authority(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    role_key: str,
    max_blast_radius: int,
    valid_from: datetime,
    actor_tenant_id: UUID,
) -> UUID:
    """Close the open grant for (team, role) and open a new one. Returns the new id.

    Raises ValueError when ``valid_from`` is not after the open grant's own start
    (that would rewrite history).
    """
    open_start = await conn.fetchval(
        """
        SELECT valid_from FROM authority_grants
        WHERE team_id = $1 AND role_key = $2 AND valid_to IS NULL
        FOR UPDATE
        """,
        team_id,
        role_key,
    )
    if open_start is not None:
        if valid_from <= open_start:
            raise ValueError("valid_from must be later than the start of the current grant")
        await conn.execute(
            """
            UPDATE authority_grants SET valid_to = $3
            WHERE team_id = $1 AND role_key = $2 AND valid_to IS NULL
            """,
            team_id,
            role_key,
            valid_from,
        )
    new_id = await conn.fetchval(
        """
        INSERT INTO authority_grants
            (team_id, role_key, max_blast_radius, valid_from, created_by_tenant_id)
        VALUES ($1, $2, $3, $4, $5)
        RETURNING id
        """,
        team_id,
        role_key,
        max_blast_radius,
        valid_from,
        actor_tenant_id,
    )
    return new_id  # type: ignore[no-any-return]
