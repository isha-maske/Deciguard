"""Creating and moving work items, and writing comments on decisions.

Three rules, all of them about not letting a derived object be a louder
version of the thing it derives from.

**A task cannot be less restricted than its decision.** Enforced by raising,
not refusing — see ``gate.work.assert_item_attachable`` for why a control that
refuses without naming an acceptable answer gets worked around.

**A comment cannot be less restricted than its decision or its parent.** Same
treatment: raised to the floor, and the response says what tier it ended up
at so the author can see it happened. Silently changing what someone asked
for is only acceptable when you then tell them.

**Who may do what.** Creating and moving work reuses
``TEAM_PROPOSE_DECISION``, which resolves to exactly the right set — owner,
admin, member, service-bot — and not by coincidence: the permission means
"may contribute to this project's record", and a task is a contribution.
Inventing a parallel ``TEAM_WRITE_WORK`` would be a second matrix to keep in
step with the first, and the failure mode of two permission matrices is that
they agree for a year and then quietly stop.

Commenting is different and deliberately wider: it needs only
``TEAM_READ_DECISION``, so a customer *can* comment. That is the point of the
feature. A client who can read a decision and cannot respond to it inside the
system responds to it outside the system, where the response is ungoverned,
unattached and invisible to whoever picks the project up next.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.auth.permissions import Permission
from mem_mcp.gate.discussion import comment_floor, effective_comment_tier, parent_tier
from mem_mcp.gate.hard_gate import resolve_reader
from mem_mcp.gate.work import assert_item_attachable
from mem_mcp.logging_setup import get_logger

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

_log = get_logger("mem_mcp.work")

VALID_STATUSES = ("todo", "in_progress", "blocked", "done")


class NotPermittedError(PermissionError):
    """The caller's role may not do this in this project."""


class NotFoundError(LookupError):
    """The project, decision or item does not exist for this caller.

    One exception for "absent" and "invisible" on purpose: a caller who can
    tell the two apart can enumerate what they may not see by watching which
    ids give which error.
    """


async def create_work_item(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    title: str,
    detail: str = "",
    decision_id: UUID | None = None,
    assignee_tenant_id: UUID | None = None,
    status: str = "todo",
    tier: str = "internal",
    effort: int = 1,
    due_at: Any = None,
) -> dict[str, Any]:
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        raise NotFoundError("project")
    if not reader.can(Permission.TEAM_PROPOSE_DECISION):
        raise NotPermittedError(f"role {reader.role_key} may not create work items")
    if status not in VALID_STATUSES:
        raise ValueError(f"unknown status: {status!r}")

    raised_from = None
    if decision_id is not None:
        effective = await assert_item_attachable(
            conn, team_id=team_id, decision_id=decision_id, tier=tier
        )
        if effective != tier:
            raised_from, tier = tier, effective

    row = await conn.fetchrow(
        """
        INSERT INTO work_items
            (team_id, decision_id, title, detail, status, tier, effort,
             assignee_tenant_id, created_by_tenant_id, due_at, completed_at)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10, CASE WHEN $5 = 'done' THEN now() END)
        RETURNING id, tier, status
        """,
        team_id,
        decision_id,
        title,
        detail,
        status,
        tier,
        effort,
        assignee_tenant_id,
        tenant_id,
        due_at,
    )
    _log.info(
        "work_item_created",
        team_id=str(team_id),
        item_id=str(row["id"]),
        tier=tier,
        tier_raised_from=raised_from,
    )
    return {
        "id": str(row["id"]),
        "tier": row["tier"],
        "status": row["status"],
        # Named, not silent. The caller asked for one tier and got another;
        # a response that hides that teaches them their choice mattered when
        # it did not.
        "tier_raised_from": raised_from,
    }


async def update_work_item(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    item_id: UUID,
    status: str | None = None,
    assignee_tenant_id: UUID | None = None,
    clear_assignee: bool = False,
    title: str | None = None,
    detail: str | None = None,
    effort: int | None = None,
) -> dict[str, Any]:
    """Move an item. Tier is deliberately not editable here.

    Re-tiering an existing item is a governance act, not a task edit: lowering
    it publishes work that was internal, and there is no undo because the
    people who saw it have seen it. If it is wrong, the item is closed and a
    new one is opened at the right tier, which leaves a trail.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        raise NotFoundError("project")
    if not reader.can(Permission.TEAM_PROPOSE_DECISION):
        raise NotPermittedError(f"role {reader.role_key} may not change work items")
    if status is not None and status not in VALID_STATUSES:
        raise ValueError(f"unknown status: {status!r}")

    # $1 and $2 are always the identity of the row; everything after is a
    # field being changed, numbered as it is added.
    args: list[Any] = [item_id, team_id]
    sets: list[str] = ["updated_at = now()"]

    def add(column: str, value: Any) -> int:
        args.append(value)
        sets.append(f"{column} = ${len(args)}")
        return len(args)

    if status is not None:
        n = add("status", status)
        # Derived here rather than trusted from the caller. Migration 0049
        # has a CHECK that a done row has a completion time and nothing else
        # does, so a caller who forgets gets a constraint violation — but the
        # more common failure is the one that does not violate anything: a
        # row moved out of done while keeping its completed_at, which makes
        # the throughput numbers wrong and errors nowhere.
        sets.append(f"completed_at = CASE WHEN ${n} = 'done' THEN now() ELSE NULL END")
    if title is not None:
        add("title", title)
    if detail is not None:
        add("detail", detail)
    if effort is not None:
        add("effort", effort)
    if clear_assignee:
        sets.append("assignee_tenant_id = NULL")
    elif assignee_tenant_id is not None:
        add("assignee_tenant_id", assignee_tenant_id)

    row = await conn.fetchrow(
        f"UPDATE work_items SET {', '.join(sets)} "
        "WHERE id = $1 AND team_id = $2 RETURNING id, status, tier",
        *args,
    )
    if row is None:
        raise NotFoundError("work item")
    return {"id": str(row["id"]), "status": row["status"], "tier": row["tier"]}


async def add_comment(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    decision_id: UUID,
    body: str,
    tier: str = "client",
    kind: str = "comment",
    parent_id: UUID | None = None,
) -> dict[str, Any]:
    """Write a comment on a decision the caller can actually see.

    The visibility check is not "is this decision in this project" but "would
    the gate have shown it to you" — otherwise a customer could comment on a
    restricted decision by guessing its id, and the error they got back (or
    did not get back) would confirm it exists.
    """
    reader = await resolve_reader(conn, tenant_id, team_id)
    if reader is None:
        raise NotFoundError("project")
    if not reader.can(Permission.TEAM_READ_DECISION):
        raise NotPermittedError(f"role {reader.role_key} may not comment")
    if kind not in ("comment", "suggestion", "question"):
        raise ValueError(f"unknown comment kind: {kind!r}")

    from mem_mcp.gate.hard_gate import read_decision

    seen = await read_decision(conn, tenant_id=tenant_id, team_id=team_id, decision_id=decision_id)
    if seen is None:
        raise NotFoundError("decision")

    floor = await comment_floor(conn, team_id=team_id, decision_id=decision_id)
    parent = (
        await parent_tier(conn, team_id=team_id, parent_id=parent_id)
        if parent_id is not None
        else None
    )
    requested = tier
    tier = effective_comment_tier(tier, floor=floor, parent=parent)

    row = await conn.fetchrow(
        """
        INSERT INTO decision_comments
            (team_id, decision_id, parent_id, body, tier, kind,
             author_tenant_id, author_role_key)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
        RETURNING id, tier, created_at
        """,
        team_id,
        decision_id,
        parent_id,
        body,
        tier,
        kind,
        tenant_id,
        reader.role_key,
    )
    _log.info(
        "decision_comment_added",
        team_id=str(team_id),
        decision_id=str(decision_id),
        tier=tier,
        role=reader.role_key,
    )
    return {
        "id": str(row["id"]),
        "tier": row["tier"],
        "tier_raised_from": requested if requested != tier else None,
        "created_at": row["created_at"].isoformat(),
    }
