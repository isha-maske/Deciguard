"""Work items, read through the gate, and progress computed over what survives it.

Two things happen here, and the second is the one with teeth.

**Reading tasks (invariant I13).** A work item attached to a decision is
visible only when that decision is visible. The join is the enforcement, in
SQL, against the same visible set the decision row filter produces — not a
Python filter applied afterwards, which is the version that gets forgotten
during a refactor. An item with no decision behind it is governed by its own
tier alone.

**Counting them.** Progress is a number, and a number computed over a filtered
set is a *different number* than the same number computed over the whole set.
If a project is 48% done and a client can see only the client-tier half of the
work, the honest answer to "how far along are you" is not 48% and it is not a
refusal — it is a percentage over what they can see, labelled as such, with
the withheld count beside it. Quietly showing the true 48% would leak the size
and shape of the hidden work; quietly showing 71% as though it were the whole
picture would be a lie with a progress bar around it. So every rollup here
carries ``items_withheld`` and the caller is expected to render it.

**Per-person breakdown needs an internal ceiling.** "Meera has eight open
tasks" is a statement about a named colleague, and the external roles —
customer, vendor — have no business reading the team's internal workload even
when every individual task is client-visible. Aggregate over the project is
fine for them; a per-person table is not. This is the disclosure rule the
memory bridge already follows, pointed at people instead of at memories:
*aggregate withholding may be reported; withholding attached to one
identifiable object may not.* A named person is an identifiable object.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.gate.hard_gate import _log, resolve_reader
from mem_mcp.gate.tiers import allowed_tiers, can_read_tier

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

MAX_ITEMS = 500

#: Roles below this ceiling get project totals only, never a per-person table.
PER_PERSON_CEILING = "internal"

# The same shape as graph_read._VISIBLE_BODY, and for the same reason: one
# definition of "which decisions exist for you", joined against by everything
# that points at a decision, so the list, the graph, the tasks and the comments
# cannot drift into disagreeing about it.
_VISIBLE_DECISIONS = """
    WITH visible AS (
        SELECT d.id FROM decisions d
        WHERE d.team_id = $1 AND d.tier = ANY($2::text[])
    )
"""

# LEFT JOIN plus the OR, rather than two queries: an item with decision_id NULL
# has nothing to inherit and stands on its own tier.
_ITEM_FILTER = """
    FROM work_items w
    LEFT JOIN visible v ON v.id = w.decision_id
    WHERE w.team_id = $1
      AND w.tier = ANY($2::text[])
      AND (w.decision_id IS NULL OR v.id IS NOT NULL)
"""

_ITEM_COLUMNS = """
    SELECT w.id, w.decision_id, w.title, w.detail, w.status, w.tier, w.effort,
           w.assignee_tenant_id, w.created_by_tenant_id, w.due_at,
           w.created_at, w.updated_at, w.completed_at
"""


def _item_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "decision_id": str(row["decision_id"]) if row["decision_id"] else None,
        "title": row["title"],
        "detail": row["detail"],
        "status": row["status"],
        "tier": row["tier"],
        "effort": int(row["effort"]),
        "assignee": str(row["assignee_tenant_id"]) if row["assignee_tenant_id"] else None,
        "created_by": str(row["created_by_tenant_id"]),
        "due_at": row["due_at"].isoformat() if row["due_at"] else None,
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
        "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
    }


def _rollup(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Totals over a list of already-visible items. Pure; no I/O, no filtering.

    Separated from the query so the arithmetic can be tested without a
    database, and so it is impossible for this function to widen what the
    query narrowed — it cannot see anything the caller did not hand it.
    """
    effort_total = sum(i["effort"] for i in items)
    effort_done = sum(i["effort"] for i in items if i["status"] == "done")
    by_status = {s: 0 for s in ("todo", "in_progress", "blocked", "done")}
    for i in items:
        by_status[i["status"]] = by_status.get(i["status"], 0) + 1
    return {
        "items": len(items),
        "effort_total": effort_total,
        "effort_done": effort_done,
        # Integer percent. A project with no work is 0% done, not undefined —
        # the alternative is a dashboard that renders "NaN%" on day one.
        "percent_done": round(100 * effort_done / effort_total) if effort_total else 0,
        "by_status": by_status,
    }


async def read_work_items(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    decision_id: UUID | None = None,
    limit: int = MAX_ITEMS,
) -> dict[str, Any] | None:
    """Work items the caller may see, with progress over exactly that set.

    None means "this project does not exist for you" — the same answer a
    project that genuinely does not exist gives.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    tiers = allowed_tiers(reader.ceiling)

    sql = _VISIBLE_DECISIONS + _ITEM_COLUMNS + _ITEM_FILTER
    args: list[Any] = [team_id, tiers]
    if decision_id is not None:
        sql += " AND w.decision_id = $3"
        args.append(decision_id)
    sql += " ORDER BY w.status = 'done', w.due_at NULLS LAST, w.created_at"
    sql += f" LIMIT {int(limit)}"

    rows = await conn.fetch(sql, *args)
    items = [_item_view(r) for r in rows]

    # Everything in the project minus everything they got. Counted in one
    # statement rather than inferred, so a change to the filter above can
    # never silently make this zero.
    total = await conn.fetchval("SELECT count(*) FROM work_items WHERE team_id = $1", team_id)
    withheld = max(0, int(total or 0) - len(items))

    out: dict[str, Any] = {
        "team_id": str(team_id),
        "role": reader.role_key,
        "tier_ceiling": reader.ceiling,
        "items": items,
        "progress": _rollup(items),
        "items_withheld": withheld,
        "per_person_visible": can_read_tier(reader.ceiling, PER_PERSON_CEILING),
        "people": [],
    }
    if out["per_person_visible"]:
        out["people"] = _by_person(items)

    await _log(
        conn,
        reader,
        "work_list",
        [UUID(i["decision_id"]) for i in items if i["decision_id"]],
        rows_withheld=withheld,
    )
    return out


def _by_person(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-assignee rollup, most loaded first. Unassigned work is its own row.

    Unassigned is included deliberately. A dashboard that lists only the
    people hides the work nobody has picked up, which is usually the work the
    owner most needs to see.
    """
    buckets: dict[str | None, list[dict[str, Any]]] = {}
    for i in items:
        buckets.setdefault(i["assignee"], []).append(i)
    out = [
        {"tenant_id": who, **_rollup(group), "open": sum(1 for g in group if g["status"] != "done")}
        for who, group in buckets.items()
    ]
    out.sort(key=lambda p: (p["tenant_id"] is None, -p["effort_total"]))
    return out


async def decision_activity(
    conn: asyncpg.Connection, *, tenant_id: UUID, team_id: UUID
) -> list[dict[str, Any]] | None:
    """Per-person decision activity: proposed, signed, drafts still waiting.

    This is the other half of "what is this person doing" — tasks measure
    execution, this measures judgement, and an owner looking at a team needs
    both. A person who signs a great deal and completes nothing, and a person
    who completes a great deal and decides nothing, are different situations
    with the same task board.

    Counted only over decisions and candidates the caller may see, and only
    for callers who may see per-person data at all. Internal ceiling and above,
    like ``_by_person``, and for the same reason.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        return None
    if not can_read_tier(reader.ceiling, PER_PERSON_CEILING):
        return []
    tiers = allowed_tiers(reader.ceiling)
    rows = await conn.fetch(
        """
        WITH signed AS (
            SELECT signed_by_tenant_id AS who, count(*) AS n
            FROM decisions WHERE team_id = $1 AND tier = ANY($2::text[])
            GROUP BY 1
        ),
        proposed AS (
            SELECT proposer_tenant_id AS who, count(*) AS n
            FROM decisions WHERE team_id = $1 AND tier = ANY($2::text[])
            GROUP BY 1
        ),
        waiting AS (
            SELECT proposer_tenant_id AS who, count(*) AS n
            FROM decision_candidates
            WHERE team_id = $1 AND state IN ('proposed','under_review')
              AND proposed_tier = ANY($2::text[])
            GROUP BY 1
        )
        SELECT who,
               COALESCE(max(signed), 0)   AS signed,
               COALESCE(max(proposed), 0) AS proposed,
               COALESCE(max(waiting), 0)  AS waiting
        FROM (
            SELECT who, n AS signed, 0 AS proposed, 0 AS waiting FROM signed
            UNION ALL SELECT who, 0, n, 0 FROM proposed
            UNION ALL SELECT who, 0, 0, n FROM waiting
        ) u
        GROUP BY who
        """,
        team_id,
        tiers,
    )
    return [
        {
            "tenant_id": str(r["who"]),
            "signed": int(r["signed"]),
            "proposed": int(r["proposed"]),
            "waiting": int(r["waiting"]),
        }
        for r in rows
    ]


async def assert_item_attachable(
    conn: asyncpg.Connection, *, team_id: UUID, decision_id: UUID, tier: str
) -> str:
    """The tier a work item must carry to hang off this decision.

    A task cannot be less restricted than the decision that caused it — "remove
    the admin console nav entry" at client tier, under a restricted decision to
    cut the admin console, discloses the decision to everyone the task reaches.
    Rather than rejecting the write and making the caller guess the right
    answer, this returns the floor and the write path raises the item to it.
    Governance that refuses without saying what would be accepted gets routed
    around, and a task created outside the system is worse than a task created
    at the right tier.
    """
    row = await conn.fetchrow(
        "SELECT tier FROM decisions WHERE id = $1 AND team_id = $2", decision_id, team_id
    )
    if row is None:
        raise ValueError("decision not found in this project")
    from mem_mcp.gate.tiers import tier_rank

    return tier if tier_rank(tier) >= tier_rank(row["tier"]) else str(row["tier"])
