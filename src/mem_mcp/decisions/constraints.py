"""Constraints as nodes, so they can be followed backwards.

A constraint stored as a string inside ``decisions.constraints`` answers one
question — what shaped this decision — and cannot answer its mirror, which is
the question that makes recording constraints worth doing at all: *given this
constraint, what has it already shaped?* When the constraint changes (the
client lifts the on-prem requirement, the budget moves, the deadline slips),
that mirror question is the whole review.

At sign time each constraint string on the committed decision is projected
into a node and linked. Projection, not relocation: the JSONB list stays on the
decision row and remains the authoritative text of what that decision was
signed under. The node is an index over those lists, which is why rebuilding it
from the decisions is always possible and no data lives only here.

Visibility is derived, never stored. A link is visible exactly when its
decision is, and a constraint exactly when at least one of its links is — so a
client who may not see a restricted decision cannot learn, from the constraint
side, that the decision exists. See ``gate.graph_read`` (invariant I12).
"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.gate import decisions_with_constraints

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

_WS = re.compile(r"\s+")

MAX_LABEL_CHARS = 300


def normalize_label(label: str) -> str:
    """Dedupe key for a constraint.

    Deliberately the same recipe as ``memory.normalize`` (NFKC, casefold, strip,
    collapse whitespace) and deliberately nothing cleverer. Matching "must run
    on-prem" to "cannot use the cloud" is a judgement, and a judgement made by a
    model is exactly what must not silently merge two governed records.
    """
    t = unicodedata.normalize("NFKC", label)
    t = _WS.sub(" ", t.strip().lower())
    return t


async def project_constraints(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    decision_id: UUID,
    constraints: list[str],
) -> list[UUID]:
    """Upsert each constraint as a node and link it to the decision.

    Called from inside ``sign_and_commit``'s transaction, so the nodes and the
    decision they describe appear together or not at all (invariant I4).
    """
    ids: list[UUID] = []
    seen: set[str] = set()
    for raw in constraints:
        label = (raw or "").strip()
        if not label:
            continue
        if len(label) > MAX_LABEL_CHARS:
            label = label[:MAX_LABEL_CHARS]
        norm = normalize_label(label)
        if not norm or norm in seen:
            continue
        seen.add(norm)

        constraint_id = await conn.fetchval(
            """
            INSERT INTO decision_constraints (team_id, label, norm_label)
            VALUES ($1, $2, $3)
            ON CONFLICT (team_id, norm_label) DO NOTHING
            RETURNING id
            """,
            team_id,
            label,
            norm,
        )
        if constraint_id is None:
            constraint_id = await conn.fetchval(
                "SELECT id FROM decision_constraints WHERE team_id = $1 AND norm_label = $2",
                team_id,
                norm,
            )
        await conn.execute(
            """
            INSERT INTO decision_constraint_links (team_id, decision_id, constraint_id)
            VALUES ($1, $2, $3)
            ON CONFLICT (decision_id, constraint_id) DO NOTHING
            """,
            team_id,
            decision_id,
            constraint_id,
        )
        ids.append(constraint_id)
    return ids


async def rebuild_for_team(conn: asyncpg.Connection, *, team_id: UUID) -> dict[str, Any]:
    """Re-project every committed decision's constraints.

    The nodes are an index, so they must be reconstructible from the decisions
    alone — if they are not, something has been stored only in the index and
    the claim that the decisions are the record is false. This function is both
    the repair tool and the test of that claim.
    """
    rows = await decisions_with_constraints(conn, team_id=team_id)
    linked = 0
    for decision_id, constraints in rows:
        ids = await project_constraints(
            conn, team_id=team_id, decision_id=decision_id, constraints=constraints
        )
        linked += len(ids)
    return {"decisions": len(rows), "links": linked}
