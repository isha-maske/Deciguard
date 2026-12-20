"""Hard Gate: the single, deterministic read path to the decision graph.

Scope filter first (is the caller in this project, with a role that may read
decisions?), then tier filter (which rows and fields does that role's ceiling
allow?). Rows above the ceiling are removed in SQL, so they never reach this
process, let alone the caller or an AI agent working for the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.auth.permissions import ROLE_PERMISSIONS, Permission
from mem_mcp.auth.rbac import get_team_role
from mem_mcp.gate.tiers import (
    allowed_tiers,
    ceiling_for_role,
    split_visible_fields,
)

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]


class SupersedeTargetError(ValueError):
    """The decision a candidate wants to supersede cannot be superseded."""


@dataclass(frozen=True)
class Reader:
    """Who is reading, in which project, and how far their role may see."""

    tenant_id: UUID
    team_id: UUID
    role_key: str
    ceiling: str

    def can(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.role_key, set())


async def resolve_reader(conn: asyncpg.Connection, tenant_id: UUID, team_id: UUID) -> Reader | None:
    """Scope filter. None means "this project does not exist for you"."""
    role = await get_team_role(conn, tenant_id, team_id)
    ceiling = ceiling_for_role(role)
    if role is None or ceiling is None:
        return None
    reader = Reader(tenant_id, team_id, role, ceiling)
    if not reader.can(Permission.TEAM_READ_DECISION):
        return None
    return reader


async def _log(
    conn: asyncpg.Connection,
    reader: Reader,
    action: str,
    ids: list[UUID],
    *,
    fields_withheld: list[str] | None = None,
    rows_withheld: int = 0,
) -> None:
    await conn.execute(
        """
        INSERT INTO decision_access_log
            (team_id, reader_tenant_id, role_key, action, decision_ids,
             tier_ceiling, fields_withheld, rows_withheld)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        """,
        reader.team_id,
        reader.tenant_id,
        reader.role_key,
        action,
        ids,
        reader.ceiling,
        sorted(set(fields_withheld or [])),
        rows_withheld,
    )


_DECISION_SELECT = """
    SELECT d.id, d.team_id, d.title, d.choice, d.reasoning, d.alternatives, d.constraints,
           d.evidence, d.tier, d.field_tiers, d.blast_radius, d.authority_flag,
           d.authority_detail, d.tier_flag, d.tier_detail, d.exposure_flag,
           d.exposure_detail, d.proposer_tenant_id,
           d.signed_by_tenant_id, d.signer_role_key, d.signed_at,
           e.new_decision_id AS superseded_by
    FROM decisions d
    LEFT JOIN decision_edges e ON e.old_decision_id = d.id AND e.kind = 'SUPERSEDE'
"""


def _shape(row: Any, reader: Reader) -> tuple[dict[str, Any], list[str]]:
    """Tier filter: build the caller's view of one decision row."""
    values = {
        "title": row["title"],
        "choice": row["choice"],
        "reasoning": row["reasoning"],
        "alternatives": row["alternatives"],
        "constraints": row["constraints"],
        "evidence": row["evidence"],
    }
    visible, withheld = split_visible_fields(
        values, row["tier"], row["field_tiers"], reader.ceiling
    )
    view: dict[str, Any] = {
        "id": str(row["id"]),
        "team_id": str(row["team_id"]),
        "tier": row["tier"],
        "state": "superseded" if row["superseded_by"] else "committed",
        "superseded_by": str(row["superseded_by"]) if row["superseded_by"] else None,
        "signed_at": row["signed_at"].isoformat(),
        **visible,
        "fields_withheld": withheld,
    }
    # Authorship, split in two.
    #
    # The signer's ROLE goes to everyone, because "this was signed by the
    # project owner" is the fact that makes a decision mean anything to a
    # client — a record of a commitment that will not say who had the
    # authority to make it is not much of a record. The signer's NAME, and
    # the proposer at all, go only to internal readers: which named employee
    # argued for what is the team's internal business, and a customer who can
    # see that one person proposes everything the owner then signs has
    # learned something about how the company works that nobody decided to
    # tell them.
    view["signer_role"] = row["signer_role_key"]
    if reader.ceiling != "client":
        view["signed_by"] = str(row["signed_by_tenant_id"])
        view["proposed_by"] = str(row["proposer_tenant_id"])
    if reader.ceiling == "restricted":
        view["authority_flag"] = row["authority_flag"]
        view["authority_detail"] = row["authority_detail"]
        view["tier_flag"] = row["tier_flag"]
        view["tier_detail"] = row["tier_detail"]
        # The exposure flag names memories that are wider than this
        # decision. It is restricted-only for the obvious reason: it is a
        # list of places the decision has already leaked, which would be a
        # useful map for anyone who should not have it.
        view["exposure_flag"] = row["exposure_flag"]
        view["exposure_detail"] = row["exposure_detail"]
        view["blast_radius"] = row["blast_radius"]
    return view, withheld


async def read_decision(
    conn: asyncpg.Connection, *, tenant_id: UUID, team_id: UUID, decision_id: UUID
) -> dict[str, Any] | None:
    """One decision as the caller may see it, or None (never says which reason)."""
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    row = await conn.fetchrow(
        _DECISION_SELECT + " WHERE d.team_id = $1 AND d.id = $2 AND d.tier = ANY($3::text[])",
        team_id,
        decision_id,
        allowed_tiers(reader.ceiling),
    )
    if row is None:
        await _log(conn, reader, "get_miss", [])
        return None
    view, withheld = _shape(row, reader)
    await _log(conn, reader, "get", [row["id"]], fields_withheld=withheld)
    return view


async def list_decisions(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    limit: int = 50,
    include_superseded: bool = False,
) -> list[dict[str, Any]] | None:
    """Decisions the caller may see, newest first. None = project not visible."""
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    tiers = allowed_tiers(reader.ceiling)
    rows = await conn.fetch(
        _DECISION_SELECT
        + """
        WHERE d.team_id = $1 AND d.tier = ANY($2::text[])
          AND ($3 OR e.id IS NULL)
        ORDER BY d.signed_at DESC
        LIMIT $4
        """,
        team_id,
        tiers,
        include_superseded,
        limit,
    )
    rows_withheld = await conn.fetchval(
        "SELECT count(*) FROM decisions WHERE team_id = $1 AND tier <> ALL($2::text[])",
        team_id,
        tiers,
    )
    views: list[dict[str, Any]] = []
    withheld_all: list[str] = []
    for row in rows:
        view, withheld = _shape(row, reader)
        views.append(view)
        withheld_all.extend(withheld)
    await _log(
        conn,
        reader,
        "list",
        [r["id"] for r in rows],
        fields_withheld=withheld_all,
        rows_withheld=int(rows_withheld or 0),
    )
    return views


async def read_candidate(
    conn: asyncpg.Connection, *, tenant_id: UUID, candidate_id: UUID
) -> dict[str, Any] | None:
    """A draft, visible only to its proposer and to roles that may sign."""
    row = await conn.fetchrow(
        "SELECT * FROM decision_candidates WHERE id = $1",
        candidate_id,
    )
    if row is None:
        return None
    reader = await resolve_reader(conn, tenant_id, row["team_id"])
    if reader is None:
        return None
    if row["proposer_tenant_id"] != tenant_id and not reader.can(Permission.TEAM_SIGN_DECISION):
        return None
    await _log(conn, reader, "candidate_get", [row["id"]])
    return {
        "id": str(row["id"]),
        "team_id": str(row["team_id"]),
        "state": row["state"],
        "title": row["title"],
        "choice": row["choice"],
        "reasoning": row["reasoning"],
        "alternatives": row["alternatives"],
        "constraints": row["constraints"],
        "evidence": row["evidence"],
        "proposed_tier": row["proposed_tier"],
        "chosen_tier": row["chosen_tier"],
        "field_tiers": row["field_tiers"],
        "blast_radius": row["blast_radius"],
        "supersedes_decision_id": (
            str(row["supersedes_decision_id"]) if row["supersedes_decision_id"] else None
        ),
        "proposer_kind": row["proposer_kind"],
        "links": row["links"],
        "memory_ids": row["memory_ids"],
        "expires_at": row["expires_at"].isoformat(),
        "decision_id": str(row["decision_id"]) if row["decision_id"] else None,
        # The UI needs to know whether to draw a Sign button; it must not infer
        # that from the role name, which is exactly the kind of duplicated
        # access logic the gate exists to prevent.
        "viewer_may_sign": reader.can(Permission.TEAM_SIGN_DECISION),
        "mine": row["proposer_tenant_id"] == tenant_id,
    }


async def list_candidates(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    states: list[str] | None = None,
    limit: int = 50,
) -> dict[str, Any] | None:
    """The review queue: drafts you proposed, plus every draft if you may sign.

    Candidates are not graph rows and carry no tier ceiling of their own — a
    draft has a *proposed* tier, which is a suggestion the reviewer may raise.
    What governs them is simpler and stricter: you see your own, and a signer
    sees all of them, because a signer's job is to look at the ones they did
    not write. The same rule ``read_candidate`` applies to one draft, applied
    to the list so the two cannot disagree.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    wanted = states or ["proposed", "under_review"]
    may_sign = reader.can(Permission.TEAM_SIGN_DECISION)
    rows = await conn.fetch(
        """
        SELECT id, state, title, choice, reasoning, alternatives, constraints, evidence,
               proposed_tier, chosen_tier, field_tiers, blast_radius, links, memory_ids,
               supersedes_decision_id, proposer_tenant_id, proposer_kind,
               created_at, expires_at, (expires_at <= now()) AS is_expired
        FROM decision_candidates
        WHERE team_id = $1 AND state = ANY($2::text[])
          AND ($3 OR proposer_tenant_id = $4)
        ORDER BY created_at DESC
        LIMIT $5
        """,
        team_id,
        wanted,
        may_sign,
        tenant_id,
        max(1, min(limit, 200)),
    )
    await _log(conn, reader, "candidate_list", [r["id"] for r in rows])
    # viewer_may_sign travels with the list rather than being re-derived from
    # the role name by whoever renders it. The gate already decided; a second
    # decision elsewhere is a second thing that can disagree with this one.
    return {
        "viewer_may_sign": may_sign,
        "role": reader.role_key,
        "candidates": _candidate_rows(rows, tenant_id),
    }


def _candidate_rows(rows: list[Any], tenant_id: UUID) -> list[dict[str, Any]]:
    return [
        {
            "id": str(r["id"]),
            "state": r["state"],
            "title": r["title"],
            "choice": r["choice"],
            "reasoning": r["reasoning"],
            "alternatives": r["alternatives"],
            "constraints": r["constraints"],
            "evidence": r["evidence"],
            "proposed_tier": r["proposed_tier"],
            "chosen_tier": r["chosen_tier"],
            "field_tiers": r["field_tiers"],
            "blast_radius": r["blast_radius"],
            "links": r["links"],
            "memory_ids": r["memory_ids"],
            "supersedes_decision_id": (
                str(r["supersedes_decision_id"]) if r["supersedes_decision_id"] else None
            ),
            "proposer_kind": r["proposer_kind"],
            "mine": r["proposer_tenant_id"] == tenant_id,
            "created_at": r["created_at"].isoformat(),
            "expires_at": r["expires_at"].isoformat(),
            "expired": bool(r["is_expired"]),
        }
        for r in rows
    ]


async def read_project_status(
    conn: asyncpg.Connection, *, tenant_id: UUID, team_id: UUID
) -> dict[str, Any] | None:
    """Status answer shaped by role: viewers get Yes/No only, nothing else."""
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    row = await conn.fetchrow(
        "SELECT completed, summary, open_items, updated_at FROM project_status WHERE team_id = $1",
        team_id,
    )
    completed = bool(row["completed"]) if row else False
    view: dict[str, Any] = {
        "completed": completed,
        "answer": "Yes" if completed else "No",
        "open_items": None,
        "summary": None,
        "updated_at": None,
    }
    withheld = ["open_items", "summary", "updated_at"]
    if reader.ceiling in ("internal", "restricted"):
        view["open_items"] = row["open_items"] if row else []
        withheld.remove("open_items")
    if reader.ceiling == "restricted":
        view["summary"] = row["summary"] if row else ""
        view["updated_at"] = row["updated_at"].isoformat() if row else None
        withheld.remove("summary")
        withheld.remove("updated_at")
    await _log(conn, reader, "status", [], fields_withheld=withheld)
    return view


# --- read helpers for the WRITE path ------------------------------------------------
# The commit service must not read the graph itself (I1), so the few reads it
# needs live here, inside the gate.


async def ensure_supersedable(
    conn: asyncpg.Connection, *, team_id: UUID, decision_id: UUID
) -> None:
    """Raise SupersedeTargetError unless the decision exists in this team and is current."""
    row = await conn.fetchrow(
        _DECISION_SELECT + " WHERE d.team_id = $1 AND d.id = $2",
        team_id,
        decision_id,
    )
    if row is None:
        raise SupersedeTargetError("the decision to supersede was not found in this project")
    if row["superseded_by"] is not None:
        raise SupersedeTargetError("that decision has already been superseded")


async def decisions_exist_in_team(
    conn: asyncpg.Connection, *, team_id: UUID, decision_ids: list[UUID]
) -> bool:
    """True when every id names a committed decision of this project.

    Used before writing an edge. It lives here, not in ``decisions.links``,
    because invariant I1 is about the direction of a SQL statement rather than
    its purpose: a SELECT against ``decisions`` from outside the gate is a
    second read path whether or not a write was what prompted it, and
    ``tests/unit/test_gate_boundary.py`` fails the build for exactly that.
    """
    found = await conn.fetchval(
        "SELECT count(*) FROM decisions WHERE team_id = $1 AND id = ANY($2::uuid[])",
        team_id,
        decision_ids,
    )
    return int(found or 0) == len(set(decision_ids))


async def edge_would_cycle(
    conn: asyncpg.Connection, *, team_id: UUID, subject: UUID, obj: UUID, kind: str
) -> bool:
    """True when ``subject -KIND-> obj`` closes a loop of the same kind.

    Walks forward from ``obj``: if ``subject`` is already reachable, the new
    edge would let ``subject`` reach itself.

    Unconditional on purpose. *Which* kinds must stay acyclic is a policy of
    the write path and stays in ``decisions.links``; the gate only answers the
    question it is asked. Deciding it here as well would put the same rule in
    two places, which is how the two come to disagree.
    """
    found = await conn.fetchval(
        """
        WITH RECURSIVE reach(id) AS (
            SELECT $3::uuid
            UNION
            SELECT e.old_decision_id
            FROM decision_edges e
            JOIN reach r ON e.new_decision_id = r.id
            WHERE e.team_id = $1 AND e.kind = $4
        )
        SELECT 1 FROM reach WHERE id = $2 LIMIT 1
        """,
        team_id,
        subject,
        obj,
        kind,
    )
    return found is not None


async def decisions_with_constraints(
    conn: asyncpg.Connection, *, team_id: UUID
) -> list[tuple[UUID, list[str]]]:
    """Every committed decision's constraint strings, for re-projecting the index.

    Ungated by design, and only reachable from the maintenance path: the
    constraint nodes are an index over these lists, so being able to rebuild
    them from the decisions is the proof that nothing lives only in the index.
    """
    rows = await conn.fetch(
        "SELECT id, constraints FROM decisions WHERE team_id = $1",
        team_id,
    )
    return [(r["id"], list(r["constraints"] or [])) for r in rows]


async def find_duplicate(
    conn: asyncpg.Connection, *, team_id: UUID, content_hash: str
) -> UUID | None:
    """A current decision in this team with identical content, if one exists."""
    found = await conn.fetchval(
        """
        SELECT d.id FROM decisions d
        LEFT JOIN decision_edges e ON e.old_decision_id = d.id AND e.kind = 'SUPERSEDE'
        WHERE d.team_id = $1 AND d.content_hash = $2 AND e.id IS NULL
        ORDER BY d.signed_at DESC LIMIT 1
        """,
        team_id,
        content_hash,
    )
    return found  # type: ignore[no-any-return]
