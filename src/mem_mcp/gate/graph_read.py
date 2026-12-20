"""Reading the decision graph without leaking through its shape.

The row-and-column matrix in ``hard_gate`` is sound for one decision and for a
list of them. A graph is not a list, and two leaks appear the moment edges are
drawn that a flat read never had.

**An edge is a disclosure.** If a client-visible decision *depends on* a
restricted one, drawing that edge tells the client a restricted decision
exists, when it was signed, and what it is adjacent to. The row filter
removed the node and the edge put it back as a silhouette. So: an edge is
visible only when **both** of its endpoints are (invariant I12). Both joins
happen in SQL against the same visible set the row filter produced, so an
invisible decision's id never enters this process.

**Derived structure inherits the column filter.** Constraints are promoted to
nodes, and a constraint node is reachable from the decisions it shaped — which
means that if a reader may see decision D but may *not* see D's ``constraints``
field, showing a constraint node attached to D hands over, through the graph,
the column the tier filter just withheld. So a constraint link is visible only
when the decision is visible **and** that decision's effective ``constraints``
tier is within the reader's ceiling. Field tiers propagate into anything
derived from the field; a graph is derived structure, not a separate store
with its own rules.

Degrees are counted over the visible set, never the true set. "This constraint
shaped 7 decisions" shown to a reader who can see 2 of them is a leak with a
number attached.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.gate.hard_gate import Reader, _log, _shape, resolve_reader
from mem_mcp.gate.tiers import allowed_tiers

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

MAX_NODES = 500

# The visible set, and for each row the effective tier of its `constraints`
# field. Everything else in this module joins against this and nothing else:
# one definition of "visible", used by the nodes, the edges and the constraints,
# so the three cannot drift apart. COALESCE mirrors `tiers.effective_field_tiers`
# — a field's own tier if it has one, otherwise the row's.
_VISIBLE_BODY = """
    visible AS (
        SELECT d.id,
               COALESCE(d.field_tiers->>'constraints', d.tier) AS constraints_tier
        FROM decisions d
        WHERE d.team_id = $1 AND d.tier = ANY($2::text[])
    )
"""
_VISIBLE_CTE = "WITH " + _VISIBLE_BODY
# A recursive sibling forces RECURSIVE onto the whole WITH clause, so the
# traversal query needs its own prefix rather than the plain one.
_VISIBLE_CTE_RECURSIVE = "WITH RECURSIVE " + _VISIBLE_BODY

_NODE_SELECT = """
    SELECT d.id, d.team_id, d.title, d.choice, d.reasoning, d.alternatives, d.constraints,
           d.evidence, d.tier, d.field_tiers, d.blast_radius, d.authority_flag,
           d.authority_detail, d.tier_flag, d.tier_detail, d.exposure_flag,
           d.exposure_detail, d.proposer_tenant_id,
           d.signed_by_tenant_id, d.signer_role_key, d.signed_at,
           sup.new_decision_id AS superseded_by
    FROM decisions d
    LEFT JOIN decision_edges sup
           ON sup.old_decision_id = d.id AND sup.kind = 'SUPERSEDE'
    WHERE d.team_id = $1 AND d.tier = ANY($2::text[])
    ORDER BY d.signed_at DESC
    LIMIT $3
"""


async def _edges(
    conn: asyncpg.Connection, team_id: UUID, tiers: list[str]
) -> tuple[list[dict[str, Any]], int]:
    """Edges with both endpoints visible, and a count of those withheld.

    The two inner joins are the whole enforcement. There is no Python-side
    filter to forget, and no code path that fetches every edge first.
    """
    rows = await conn.fetch(
        _VISIBLE_CTE
        + """
        SELECT e.id, e.new_decision_id, e.old_decision_id, e.kind, e.created_at
        FROM decision_edges e
        JOIN visible a ON a.id = e.new_decision_id
        JOIN visible b ON b.id = e.old_decision_id
        WHERE e.team_id = $1
        ORDER BY e.created_at
        """,
        team_id,
        tiers,
    )
    withheld = await conn.fetchval(
        _VISIBLE_CTE
        + """
        SELECT count(*) FROM decision_edges e
        WHERE e.team_id = $1
          AND NOT (
              e.new_decision_id IN (SELECT id FROM visible)
              AND e.old_decision_id IN (SELECT id FROM visible)
          )
        """,
        team_id,
        tiers,
    )
    edges = [
        {
            "id": str(r["id"]),
            # Read left to right: subject KIND object.
            "from": str(r["new_decision_id"]),
            "to": str(r["old_decision_id"]),
            "kind": r["kind"],
        }
        for r in rows
    ]
    return edges, int(withheld or 0)


async def _constraints(
    conn: asyncpg.Connection, team_id: UUID, tiers: list[str]
) -> list[dict[str, Any]]:
    """Constraint nodes reachable through a visible decision's visible field.

    The ``constraints_tier`` predicate is the column filter following the data
    into derived structure. Drop it and a viewer who may read a decision but
    not its constraints gets the constraints anyway, by walking the graph.
    """
    rows = await conn.fetch(
        _VISIBLE_CTE
        + """
        SELECT c.id, c.label, count(*) AS degree,
               array_agg(l.decision_id ORDER BY l.created_at) AS decision_ids
        FROM decision_constraints c
        JOIN decision_constraint_links l ON l.constraint_id = c.id
        JOIN visible v ON v.id = l.decision_id
        WHERE c.team_id = $1 AND v.constraints_tier = ANY($2::text[])
        GROUP BY c.id, c.label
        ORDER BY count(*) DESC, c.label
        """,
        team_id,
        tiers,
    )
    return [
        {
            "id": str(r["id"]),
            "label": r["label"],
            "degree": int(r["degree"]),
            "decision_ids": [str(d) for d in r["decision_ids"]],
        }
        for r in rows
    ]


async def read_graph(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    limit: int = MAX_NODES,
    include_constraints: bool = True,
) -> dict[str, Any] | None:
    """The whole project graph as the caller may see it.

    None means the project does not exist for you — the same answer a project
    you are not in gives, because distinguishing the two is itself a disclosure.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    tiers = allowed_tiers(reader.ceiling)
    limit = max(1, min(limit, MAX_NODES))

    rows = await conn.fetch(_NODE_SELECT, team_id, tiers, limit)
    nodes: list[dict[str, Any]] = []
    withheld_fields: list[str] = []
    for row in rows:
        view, withheld = _shape(row, reader)
        nodes.append(view)
        withheld_fields.extend(withheld)

    edges, edges_withheld = await _edges(conn, team_id, tiers)
    # Nodes are capped at `limit`; an edge whose endpoint fell off the end of
    # the page would dangle in the UI. Trim those here rather than teaching
    # every renderer to cope with a node that is not in the payload.
    #
    # This trim is about PAGINATION, not about tiers. It happens to also
    # remove an above-ceiling endpoint, which is why a test that only called
    # read_graph could not tell whether the SQL join in _edges was doing
    # anything at all — deleting that join left every test green. Two guards
    # where one is load-bearing and the other is invisible is not defence in
    # depth; it is one guard and one illusion. The tier guard is therefore
    # tested directly against _edges (test_capture_and_graph.py), and this
    # line is free to be only what it says it is.
    present = {n["id"] for n in nodes}
    edges = [e for e in edges if e["from"] in present and e["to"] in present]

    rows_withheld = await conn.fetchval(
        "SELECT count(*) FROM decisions WHERE team_id = $1 AND tier <> ALL($2::text[])",
        team_id,
        tiers,
    )
    constraints = await _constraints(conn, team_id, tiers) if include_constraints else []
    # A constraint may point at a decision that the node cap trimmed away.
    constraints = [
        {**c, "decision_ids": [d for d in c["decision_ids"] if d in present]} for c in constraints
    ]
    constraints = [c for c in constraints if c["decision_ids"]]

    await _log(
        conn,
        reader,
        "graph",
        [r["id"] for r in rows],
        fields_withheld=withheld_fields,
        rows_withheld=int(rows_withheld or 0),
    )
    return {
        "team_id": str(team_id),
        "role": reader.role_key,
        "tier_ceiling": reader.ceiling,
        "nodes": nodes,
        "edges": edges,
        "constraints": constraints,
        # Stated, not hidden. A reader who can see that eleven decisions and
        # four edges exist beyond their ceiling knows the shape of what they
        # are missing and can go and ask for it — which is a different thing
        # from being shown it, and a good deal more honest than pretending the
        # graph they have is the whole graph.
        "withheld": {
            "rows": int(rows_withheld or 0),
            "edges": edges_withheld,
            "fields": sorted(set(withheld_fields)),
        },
    }


async def read_neighbourhood(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    decision_id: UUID,
    depth: int = 1,
) -> dict[str, Any] | None:
    """The subgraph within ``depth`` hops of one decision, filtered the same way.

    The traversal walks only visible decisions, so a path that would have gone
    *through* a restricted decision stops there instead of jumping over it. A
    graph that silently bridged an invisible node would let a client infer the
    hidden node from the fact that two of its neighbours are connected.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    tiers = allowed_tiers(reader.ceiling)
    depth = max(1, min(depth, 4))

    seed = await conn.fetchval(
        "SELECT id FROM decisions WHERE team_id = $1 AND id = $2 AND tier = ANY($3::text[])",
        team_id,
        decision_id,
        tiers,
    )
    if seed is None:
        await _log(conn, reader, "graph_miss", [])
        return None

    ids = await conn.fetch(
        _VISIBLE_CTE_RECURSIVE
        + """
        , walk(id, hops) AS (
            SELECT $3::uuid, 0
            UNION
            SELECT CASE WHEN e.new_decision_id = w.id THEN e.old_decision_id
                        ELSE e.new_decision_id END,
                   w.hops + 1
            FROM decision_edges e
            JOIN walk w ON w.id IN (e.new_decision_id, e.old_decision_id)
            JOIN visible va ON va.id = e.new_decision_id
            JOIN visible vb ON vb.id = e.old_decision_id
            WHERE e.team_id = $1 AND w.hops < $4
        )
        SELECT DISTINCT id FROM walk
        """,
        team_id,
        tiers,
        decision_id,
        depth,
    )
    wanted = [r["id"] for r in ids]

    rows = await conn.fetch(
        """
        SELECT d.id, d.team_id, d.title, d.choice, d.reasoning, d.alternatives, d.constraints,
               d.evidence, d.tier, d.field_tiers, d.blast_radius, d.authority_flag,
               d.authority_detail, d.tier_flag, d.tier_detail, d.exposure_flag,
               d.exposure_detail, d.proposer_tenant_id,
               d.signed_by_tenant_id, d.signer_role_key, d.signed_at,
               sup.new_decision_id AS superseded_by
        FROM decisions d
        LEFT JOIN decision_edges sup
               ON sup.old_decision_id = d.id AND sup.kind = 'SUPERSEDE'
        WHERE d.team_id = $1 AND d.id = ANY($2::uuid[]) AND d.tier = ANY($3::text[])
        ORDER BY d.signed_at DESC
        """,
        team_id,
        wanted,
        tiers,
    )
    nodes: list[dict[str, Any]] = []
    withheld_fields: list[str] = []
    for row in rows:
        view, withheld = _shape(row, reader)
        nodes.append(view)
        withheld_fields.extend(withheld)

    present = {n["id"] for n in nodes}
    all_edges, edges_withheld = await _edges(conn, team_id, tiers)
    edges = [e for e in all_edges if e["from"] in present and e["to"] in present]

    await _log(
        conn,
        reader,
        "graph_neighbourhood",
        [r["id"] for r in rows],
        fields_withheld=withheld_fields,
    )
    rows_withheld = await conn.fetchval(
        "SELECT count(*) FROM decisions WHERE team_id = $1 AND tier <> ALL($2::text[])",
        team_id,
        tiers,
    )
    # Same keys as read_graph, including the ones that are always empty here.
    # A renderer that has to ask which flavour of graph it was handed before it
    # can read a field is a renderer that will eventually guess wrong.
    return {
        "team_id": str(team_id),
        "root": str(decision_id),
        "depth": depth,
        "role": reader.role_key,
        "tier_ceiling": reader.ceiling,
        "nodes": nodes,
        "edges": edges,
        "constraints": [],
        "withheld": {
            "rows": int(rows_withheld or 0),
            "edges": edges_withheld,
            "fields": sorted(set(withheld_fields)),
        },
    }


async def read_constraint_impact(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    constraint_id: UUID,
) -> dict[str, Any] | None:
    """Every decision this constraint shaped, as the caller may see them.

    The question that justifies promoting constraints to nodes: when a
    constraint changes, which signed decisions were standing on it?
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    tiers = allowed_tiers(reader.ceiling)

    label = await conn.fetchval(
        "SELECT label FROM decision_constraints WHERE team_id = $1 AND id = $2",
        team_id,
        constraint_id,
    )
    if label is None:
        return None

    rows = await conn.fetch(
        _VISIBLE_CTE
        + """
        SELECT d.id, d.team_id, d.title, d.choice, d.reasoning, d.alternatives, d.constraints,
               d.evidence, d.tier, d.field_tiers, d.blast_radius, d.authority_flag,
               d.authority_detail, d.tier_flag, d.tier_detail, d.exposure_flag,
               d.exposure_detail, d.proposer_tenant_id,
               d.signed_by_tenant_id, d.signer_role_key, d.signed_at,
               sup.new_decision_id AS superseded_by
        FROM decision_constraint_links l
        JOIN visible v ON v.id = l.decision_id AND v.constraints_tier = ANY($2::text[])
        JOIN decisions d ON d.id = l.decision_id
        LEFT JOIN decision_edges sup
               ON sup.old_decision_id = d.id AND sup.kind = 'SUPERSEDE'
        WHERE l.team_id = $1 AND l.constraint_id = $3
        ORDER BY d.signed_at DESC
        """,
        team_id,
        tiers,
        constraint_id,
    )
    if not rows:
        # Nothing visible is attached to it, so for this reader the constraint
        # does not exist. Saying "it exists but you may see none of it" would
        # confirm restricted decisions by their absence.
        await _log(conn, reader, "constraint_miss", [])
        return None

    nodes: list[dict[str, Any]] = []
    withheld_fields: list[str] = []
    for row in rows:
        view, withheld = _shape(row, reader)
        nodes.append(view)
        withheld_fields.extend(withheld)

    await _log(
        conn,
        reader,
        "constraint_impact",
        [r["id"] for r in rows],
        fields_withheld=withheld_fields,
    )
    return {
        "constraint_id": str(constraint_id),
        "label": label,
        "decisions": nodes,
        "withheld": {"fields": sorted(set(withheld_fields))},
    }


__all__ = [
    "MAX_NODES",
    "Reader",
    "read_constraint_impact",
    "read_graph",
    "read_neighbourhood",
]
