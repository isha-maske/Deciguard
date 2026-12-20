"""Comments on a decision: one thread, read differently by different people.

A client who can see a decision has, until this module, no governed way to
respond to it. They mail someone. The response lands in an inbox, detached
from the decision, invisible to everyone who joins later, and the system's
claim to be the record of how the project was decided quietly stops being
true at the first disagreement.

The design question is not whether to let them comment but what a thread
*is* when its readers have different ceilings. Two wrong answers:

*One tier for the whole thread.* Either the client's question is restricted —
so they cannot see their own words — or the team's answer is client-visible,
so there is nowhere to discuss the thing candidly and the discussion moves to
email, which is where it was before.

*A separate client-facing thread.* Two threads to keep in sync, and the
internal one inevitably contains the sentence the client was supposed to see.

So: **per-row tiers inside a single thread** (invariant I13 again). The client
asks at ``client`` tier and sees it. The team replies at ``internal`` and the
client does not. Nobody moves the conversation anywhere, which matters because
moving it is the step that gets skipped.

Two constraints hold the thing together.

**A comment inherits the decision's floor.** A comment on a ``restricted``
decision cannot be ``client`` — it would quote, paraphrase or merely imply the
decision to someone the gate removed it from. ``comment_floor`` returns the
minimum; the write path raises to it rather than refusing.

**A reply cannot be less restricted than its parent.** Answers quote
questions. A ``client``-tier reply to an ``internal`` question is a leak with
a quotation mark in front of it. Enforced at write time, because by read time
the text already exists.

What this module does *not* do is tell a client how much of the thread they
are missing. The aggregate count is withheld deliberately: "3 replies you
cannot see" attached to one identifiable decision tells the client that this
specific decision generated internal argument, which is often the whole
secret. Aggregate withholding may be reported; withholding attached to one
identifiable object may not. The decisions list says how many decisions were
withheld in total, and a thread says nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.gate.hard_gate import _log, resolve_reader
from mem_mcp.gate.tiers import allowed_tiers, can_read_tier, tier_rank

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

COMMENT_KINDS = ("comment", "suggestion", "question")


def _view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "decision_id": str(row["decision_id"]),
        "parent_id": str(row["parent_id"]) if row["parent_id"] else None,
        "body": row["body"],
        "tier": row["tier"],
        "kind": row["kind"],
        "author": str(row["author_tenant_id"]),
        "author_role": row["author_role_key"],
        "created_at": row["created_at"].isoformat(),
    }


async def read_comments(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    decision_id: UUID,
) -> list[dict[str, Any]] | None:
    """The thread on one decision, filtered twice.

    First the decision has to be visible at all — a thread is not a side door
    into a decision the row filter removed. Then each comment's own tier is
    checked. Both in SQL; the invisible rows never reach this process.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    tiers = allowed_tiers(reader.ceiling)
    rows = await conn.fetch(
        """
        WITH visible AS (
            SELECT d.id FROM decisions d
            WHERE d.team_id = $1 AND d.tier = ANY($2::text[])
        )
        SELECT c.id, c.decision_id, c.parent_id, c.body, c.tier, c.kind,
               c.author_tenant_id, c.author_role_key, c.created_at
        FROM decision_comments c
        JOIN visible v ON v.id = c.decision_id
        WHERE c.team_id = $1 AND c.decision_id = $3 AND c.tier = ANY($2::text[])
        ORDER BY c.created_at
        """,
        team_id,
        tiers,
        decision_id,
    )
    views = [_view(r) for r in rows]
    await _log(conn, reader, "comment_list", [decision_id])
    return views


async def read_recent_comments(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    limit: int = 20,
) -> list[dict[str, Any]] | None:
    """Latest discussion across the project, for the dashboard feed.

    Same two filters as ``read_comments``. A feed is a list of comments, and a
    list of comments is not a different security context from one comment —
    but it is a very easy place to forget that, so the join is repeated here
    rather than the rows being fetched and trimmed.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    tiers = allowed_tiers(reader.ceiling)
    rows = await conn.fetch(
        """
        WITH visible AS (
            SELECT d.id, d.title,
                   COALESCE(d.field_tiers->>'title', d.tier) AS title_tier
            FROM decisions d
            WHERE d.team_id = $1 AND d.tier = ANY($2::text[])
        )
        SELECT c.id, c.decision_id, c.parent_id, c.body, c.tier, c.kind,
               c.author_tenant_id, c.author_role_key, c.created_at,
               v.title AS decision_title, v.title_tier
        FROM decision_comments c
        JOIN visible v ON v.id = c.decision_id
        WHERE c.team_id = $1 AND c.tier = ANY($2::text[])
        ORDER BY c.created_at DESC
        LIMIT $3
        """,
        team_id,
        tiers,
        limit,
    )
    out = []
    for r in rows:
        view = _view(r)
        # The row filter made the decision visible; it says nothing about the
        # `title` *field*, which can carry a tier of its own above the row's.
        # A feed that prints the title because the row survived would hand
        # over the exact column the tier filter withholds on the decision's
        # own page — the leak being a different screen, not a different rule.
        view["decision_title"] = (
            r["decision_title"] if can_read_tier(reader.ceiling, r["title_tier"]) else None
        )
        out.append(view)
    if out:
        await _log(conn, reader, "comment_feed", [UUID(c["decision_id"]) for c in out])
    return out


async def comment_floor(conn: asyncpg.Connection, *, team_id: UUID, decision_id: UUID) -> str:
    """The least restricted tier a comment on this decision may carry."""
    row = await conn.fetchrow(
        "SELECT tier FROM decisions WHERE id = $1 AND team_id = $2", decision_id, team_id
    )
    if row is None:
        raise ValueError("decision not found in this project")
    return str(row["tier"])


async def parent_tier(conn: asyncpg.Connection, *, team_id: UUID, parent_id: UUID) -> str:
    """The tier of the comment being replied to, so a reply cannot go below it."""
    row = await conn.fetchrow(
        "SELECT tier FROM decision_comments WHERE id = $1 AND team_id = $2",
        parent_id,
        team_id,
    )
    if row is None:
        raise ValueError("parent comment not found in this project")
    return str(row["tier"])


def effective_comment_tier(requested: str, *, floor: str, parent: str | None) -> str:
    """Raise a requested tier to whichever floor applies. Pure.

    Never lowers. The caller asks for a tier and gets back one at least as
    restricted; there is no input to this function that produces a comment
    more visible than the decision it is attached to or the comment it answers.
    """
    best = requested
    for candidate in (floor, parent):
        if candidate is not None and tier_rank(candidate) > tier_rank(best):
            best = candidate
    return best
