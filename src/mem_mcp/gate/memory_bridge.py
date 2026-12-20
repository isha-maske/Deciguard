"""Reads that cross between the governed store and the memory store.

Three reads live here rather than in ``decisions/`` for the same reason
``ensure_supersedable`` does: anything that returns decisions, or decides what
a caller may learn about them, belongs to the gate.

One of them leaks in a way the graph did not, and the difference is worth
stating because it changes the rule.

``read_graph`` tells a reader how much was withheld — "1 decision, 1 link" —
and that is defensible: it is an aggregate over the project, so it says
something exists without saying what, where, or what it touches. A reader who
knows the graph they hold is partial can go and ask, which is a better outcome
than being shown a tidy graph they wrongly believe is complete.

``read_memory_decisions`` cannot do the same. "This memory is governed by 1
decision you may not see" pins a hidden record to a specific visible object.
A customer reading a memory about the admin console would learn that a
restricted decision exists *about the admin console* — which is most of what
the tier was hiding. So this read returns what is visible and says nothing
at all about the rest.

> Aggregate withholding may be reported. Withholding attached to one
> identifiable object may not, because the object is the other half of the
> answer.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.auth.permissions import Permission
from mem_mcp.gate.hard_gate import _log, _shape, resolve_reader
from mem_mcp.gate.tiers import allowed_tiers

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

_WORD = re.compile(r"[a-z0-9]+")
_STOPISH = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "their",
        "will",
        "would",
        "should",
        "could",
        "about",
        "which",
        "there",
        "where",
        "when",
        "than",
        "then",
        "them",
        "they",
        "have",
        "has",
        "had",
        "been",
        "being",
        "were",
        "was",
        "use",
        "using",
        "used",
        "our",
        "its",
        "not",
        "but",
        "all",
        "any",
        "are",
    }
)
MIN_RANK = 0.05
MAX_SUGGESTIONS = 10


async def memory_visibility(
    conn: asyncpg.Connection, *, team_id: UUID, memory_ids: list[UUID]
) -> dict[UUID, str]:
    """Visibility of each memory that exists in this project, by id.

    Write-path helper: the commit service needs to know how widely a memory is
    readable in order to judge whether a decision is narrower than it. Ids
    absent from the result do not exist here, which is what the caller records
    as a skipped link.
    """
    rows = await conn.fetch(
        """
        SELECT id, visibility FROM memories
        WHERE team_id = $1 AND id = ANY($2::uuid[]) AND deleted_at IS NULL
        """,
        team_id,
        memory_ids,
    )
    return {r["id"]: r["visibility"] for r in rows}


async def read_decision_memories(
    conn: asyncpg.Connection, *, tenant_id: UUID, team_id: UUID, decision_id: UUID
) -> list[dict[str, Any]] | None:
    """Memories behind a decision the caller may read.

    Gated on the decision, not on the memories: if you may not see the
    decision you get nothing, and if you may, the memories are ones you could
    have read directly anyway — they are team-visible, which is the whole
    problem this is surfacing.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    visible = await conn.fetchval(
        "SELECT id FROM decisions WHERE team_id = $1 AND id = $2 AND tier = ANY($3::text[])",
        team_id,
        decision_id,
        allowed_tiers(reader.ceiling),
    )
    if visible is None:
        await _log(conn, reader, "decision_memories_miss", [])
        return None
    rows = await conn.fetch(
        """
        SELECT dm.memory_id, dm.kind, dm.memory_visibility_at_link, dm.created_at,
               m.content, m.visibility, m.type, m.deleted_at
        FROM decision_memories dm
        LEFT JOIN memories m ON m.id = dm.memory_id
        WHERE dm.team_id = $1 AND dm.decision_id = $2
        ORDER BY dm.created_at
        """,
        team_id,
        decision_id,
    )
    await _log(conn, reader, "decision_memories", [decision_id])
    out: list[dict[str, Any]] = []
    for r in rows:
        # "unavailable" rather than "deleted": RLS can also hide a memory
        # from this particular reader, and the two are indistinguishable
        # from here. Calling that "deleted" would be a confident claim we
        # cannot support, and a reader chasing a decision's provenance
        # would be told the source is gone when it is merely not theirs.
        unavailable = r["content"] is None or r["deleted_at"] is not None
        out.append(
            {
                "memory_id": str(r["memory_id"]),
                "kind": r["kind"],
                # What it was when the decision was signed, and what it is now.
                # A memory narrowed after the fact does not un-sign anything,
                # and a memory widened after the fact is new information.
                "visibility_at_link": r["memory_visibility_at_link"],
                "visibility_now": None if unavailable else r["visibility"],
                "type": None if unavailable else r["type"],
                "excerpt": None if unavailable else (r["content"] or "")[:400],
                "unavailable": unavailable,
            }
        )
    return out


async def read_memory_decisions(
    conn: asyncpg.Connection, *, tenant_id: UUID, team_id: UUID, memory_id: UUID
) -> list[dict[str, Any]] | None:
    """Decisions that govern a memory, filtered to what the caller may read.

    Deliberately silent about what it removed. See the module docstring: a
    withheld count here would tie a hidden decision to a named memory, which
    is most of what the tier was protecting.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    rows = await conn.fetch(
        """
        SELECT d.id, d.team_id, d.title, d.choice, d.reasoning, d.alternatives, d.constraints,
               d.evidence, d.tier, d.field_tiers, d.blast_radius, d.authority_flag,
               d.authority_detail, d.tier_flag, d.tier_detail, d.exposure_flag,
               d.exposure_detail, d.proposer_tenant_id, d.signed_by_tenant_id,
               d.signer_role_key, d.signed_at,
               sup.new_decision_id AS superseded_by, dm.kind AS link_kind
        FROM decision_memories dm
        JOIN decisions d ON d.id = dm.decision_id
        LEFT JOIN decision_edges sup
               ON sup.old_decision_id = d.id AND sup.kind = 'SUPERSEDE'
        WHERE dm.team_id = $1 AND dm.memory_id = $2 AND d.tier = ANY($3::text[])
        ORDER BY d.signed_at DESC
        """,
        team_id,
        memory_id,
        allowed_tiers(reader.ceiling),
    )
    out: list[dict[str, Any]] = []
    withheld_fields: list[str] = []
    for row in rows:
        view, withheld = _shape(row, reader)
        view["link_kind"] = row["link_kind"]
        out.append(view)
        withheld_fields.extend(withheld)
    await _log(
        conn,
        reader,
        "memory_decisions",
        [r["id"] for r in rows],
        fields_withheld=withheld_fields,
    )
    return out


def _or_query(text: str) -> str | None:
    """Build a safe tsquery from free text.

    Tokens are stripped to ``[a-z0-9]`` before they reach the database, so
    there is no tsquery syntax to inject and no need to quote. OR rather than
    AND because this is a "does anything look like this" scan, not a search:
    requiring every word would miss the paraphrase, which is the case worth
    catching.
    """
    seen: list[str] = []
    for token in _WORD.findall(text.lower()):
        if len(token) < 4 or token in _STOPISH or token in seen:
            continue
        seen.append(token)
        if len(seen) >= 12:
            break
    return " | ".join(seen) if seen else None


async def scan_memory_overlap(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    text: str,
    limit: int = MAX_SUGGESTIONS,
) -> list[dict[str, Any]] | None:
    """Team-visible memories that look like they restate this decision.

    A suggestion, never a verdict. The deterministic exposure flag covers
    memories the proposer *declared*; this covers the ones nobody declared,
    which is the common case — an agent wrote a memory three turns before
    anyone thought of the decision.

    Deliberately full-text rather than embeddings. The gate performs no model
    inference (P6, and the whole reason the Hard Gate is deterministic), and a
    similarity score from a model would put a judgement inside the one
    component whose output has to be reproducible. Lexical overlap can be
    recomputed by hand from the row; a cosine distance cannot.

    Requires signing rights: it is a review aid, and it reaches across into
    memories the reader can already see.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None or not reader.can(Permission.TEAM_SIGN_DECISION):
        return None
    query = _or_query(text)
    if query is None:
        return []
    rows = await conn.fetch(
        """
        SELECT id, content, visibility, type,
               ts_rank(content_tsv, to_tsquery('english', $2)) AS rank
        FROM memories
        WHERE team_id = $1
          AND deleted_at IS NULL
          AND is_current
          AND visibility = 'team'
          AND content_tsv @@ to_tsquery('english', $2)
        ORDER BY rank DESC
        LIMIT $3
        """,
        team_id,
        query,
        max(1, min(limit, MAX_SUGGESTIONS)),
    )
    return [
        {
            "memory_id": str(r["id"]),
            "excerpt": (r["content"] or "")[:300],
            "visibility": r["visibility"],
            "type": r["type"],
            "rank": round(float(r["rank"]), 4),
        }
        for r in rows
        if float(r["rank"]) >= MIN_RANK
    ]


__all__ = [
    "memory_visibility",
    "read_decision_memories",
    "read_memory_decisions",
    "scan_memory_overlap",
]
