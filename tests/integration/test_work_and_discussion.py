"""Invariant I13, end to end: a row that points at a decision inherits its visibility.

Tasks and comments are both *derived* objects — they exist because a decision
does, and they describe it. That makes them the obvious way to leak one. A
client who cannot read "cut the admin console from v1" learns it anyway from
a task called "remove the admin console nav entry", assigned to a named person
and 60% done; or from a thread on a decision they cannot see; or from a count
of how much work they are not allowed to look at.

Every test here is one of those routes, closed.

Runs as the production application role, so RLS and the table grants are real.
Skips when MEM_MCP_TEST_DSN is unset.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest

from mem_mcp.db import tenant_tx
from mem_mcp.gate import read_comments, read_recent_comments, read_work_items
from mem_mcp.gate.work import _rollup
from mem_mcp.work import NotPermittedError, add_comment, create_work_item, update_work_item
from mem_mcp.work.service import NotFoundError

# Reusing the governance suite's world rather than building a second one: the
# point of these tests is that the NEW tables obey the SAME filter as the old
# ones, and a separate fixture would let the two drift apart silently.
from tests.integration.test_deciguard_governance import (  # noqa: F401
    World,
    app_pool,
    ctx,
    evidence,
    propose,
    review,
    world,
)

pytestmark = pytest.mark.integration


async def signed(w: World, *, tier: str = "internal", title: str | None = None) -> UUID:
    """A committed decision at a chosen tier, through the real path."""
    from mem_mcp.mcp.tools.decision_sign import DecisionSignInput, DecisionSignTool

    cand = await propose(w, "member", title=title or f"Decision {uuid4()}")
    await review(w, cand, "admin", action="open", chosen_tier=tier)
    out = await DecisionSignTool()(ctx(w, "admin"), DecisionSignInput(candidate_id=cand))
    return UUID(str(out.decision_id))  # type: ignore[attr-defined]


async def as_person(w: World, who: str) -> Any:
    return tenant_tx(w.app_pool, w.people[who])


# --------------------------------------------------------------------- tasks


async def test_a_task_cannot_outlive_its_decisions_visibility(world: World) -> None:
    """The headline case. The task names the secret; the decision is restricted."""
    secret = await signed(world, tier="restricted")
    async with await as_person(world, "owner") as conn:
        await create_work_item(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            title="Remove the admin console nav entry",
            decision_id=secret,
            tier="restricted",
        )

    async with await as_person(world, "customer") as conn:
        seen = await read_work_items(conn, tenant_id=world.people["customer"], team_id=world.team)
    assert seen is not None
    titles = [i["title"] for i in seen["items"]]
    assert "Remove the admin console nav entry" not in titles
    # And the fact that something was removed is reported, because a silent
    # omission teaches the reader there is no work rather than no access.
    assert seen["items_withheld"] >= 1


async def test_a_task_is_raised_to_its_decisions_tier(world: World) -> None:
    """Asking for `client` under a restricted decision gets you `restricted`.

    Raised rather than refused, and the response says it happened — a control
    that refuses without naming an acceptable answer gets routed around, and
    a task created outside the system is worse than one at the right tier.
    """
    secret = await signed(world, tier="restricted")
    async with await as_person(world, "owner") as conn:
        made = await create_work_item(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            title="Quietly do the thing",
            decision_id=secret,
            tier="client",
        )
    assert made["tier"] == "restricted"
    assert made["tier_raised_from"] == "client"


async def test_a_task_may_be_more_restricted_than_its_decision(world: World) -> None:
    """The floor is a floor, not an assignment. Raising above it is allowed."""
    public = await signed(world, tier="client")
    async with await as_person(world, "owner") as conn:
        made = await create_work_item(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            title="Internal follow-up on a public decision",
            decision_id=public,
            tier="restricted",
        )
    assert made["tier"] == "restricted"
    assert made["tier_raised_from"] is None

    async with await as_person(world, "customer") as conn:
        seen = await read_work_items(conn, tenant_id=world.people["customer"], team_id=world.team)
    assert "Internal follow-up on a public decision" not in [
        i["title"] for i in (seen or {}).get("items", [])
    ]


async def test_a_standalone_task_obeys_only_its_own_tier(world: World) -> None:
    """Nothing to inherit from: the LEFT JOIN must not drop it."""
    async with await as_person(world, "owner") as conn:
        await create_work_item(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            title="Quarterly dependency sweep",
            tier="client",
        )
    async with await as_person(world, "customer") as conn:
        seen = await read_work_items(conn, tenant_id=world.people["customer"], team_id=world.team)
    assert "Quarterly dependency sweep" in [i["title"] for i in (seen or {})["items"]]


async def test_progress_is_computed_over_the_visible_set(world: World) -> None:
    """Two roles, two honest percentages — not one true number shown twice.

    The customer must not be told the project's real completion, because the
    denominator would describe work they cannot see. They get a percentage
    over their own view, and the withheld count beside it.
    """
    public = await signed(world, tier="client")
    secret = await signed(world, tier="restricted")
    async with await as_person(world, "owner") as conn:
        tid = world.people["owner"]
        # Visible to everyone, not done.
        await create_work_item(
            conn,
            tenant_id=tid,
            team_id=world.team,
            title="Public work",
            decision_id=public,
            tier="client",
            effort=5,
        )
        # Invisible to the customer, done. Including it in their denominator
        # would be a leak; excluding it silently would be a lie.
        await create_work_item(
            conn,
            tenant_id=tid,
            team_id=world.team,
            title="Secret work",
            decision_id=secret,
            tier="restricted",
            effort=5,
            status="done",
        )

    async with await as_person(world, "owner") as conn:
        boss = await read_work_items(conn, tenant_id=world.people["owner"], team_id=world.team)
    async with await as_person(world, "customer") as conn:
        client = await read_work_items(conn, tenant_id=world.people["customer"], team_id=world.team)
    assert boss is not None and client is not None
    assert boss["progress"]["percent_done"] == 50
    assert client["progress"]["percent_done"] == 0
    assert client["items_withheld"] >= 1


async def test_per_person_breakdown_needs_an_internal_ceiling(world: World) -> None:
    """ "Meera has eight open tasks" is a fact about a person, not a project."""
    async with await as_person(world, "owner") as conn:
        await create_work_item(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            title="Something client-visible",
            assignee_tenant_id=world.people["member"],
            tier="client",
        )

    for who, expected in (
        ("owner", True),
        ("member", True),
        ("customer", False),
        ("vendor", False),
        ("viewer", False),
    ):
        async with await as_person(world, who) as conn:
            seen = await read_work_items(conn, tenant_id=world.people[who], team_id=world.team)
        assert seen is not None, who
        assert seen["per_person_visible"] is expected, who
        if not expected:
            # Not merely empty — absent. An empty list that a later refactor
            # fills in would pass a weaker assertion.
            assert seen["people"] == [], who
        else:
            assert any(p["tenant_id"] == str(world.people["member"]) for p in seen["people"])


async def test_a_viewer_may_read_the_board_but_not_write_to_it(world: World) -> None:
    for who in ("viewer", "customer", "vendor"):
        async with await as_person(world, who) as conn:
            with pytest.raises(NotPermittedError):
                await create_work_item(
                    conn,
                    tenant_id=world.people[who],
                    team_id=world.team,
                    title="I should not exist",
                    tier="client",
                )


async def test_moving_an_item_out_of_done_clears_its_completion_time(world: World) -> None:
    """The CHECK catches a done row with no timestamp; this catches the reverse."""
    tid = world.people["owner"]
    async with await as_person(world, "owner") as conn:
        made = await create_work_item(
            conn,
            tenant_id=tid,
            team_id=world.team,
            title="Reopen me",
            tier="internal",
            status="done",
        )
        await update_work_item(
            conn,
            tenant_id=tid,
            team_id=world.team,
            item_id=UUID(made["id"]),
            status="in_progress",
        )
        seen = await read_work_items(conn, tenant_id=tid, team_id=world.team)
    item = next(i for i in (seen or {})["items"] if i["id"] == made["id"])
    assert item["status"] == "in_progress"
    assert item["completed_at"] is None


# ------------------------------------------------------------------ comments


async def test_one_thread_two_readings(world: World) -> None:
    """The whole design, in one test.

    A customer asks in public. The team answers in public. Then the team says
    the real thing internally. The customer sees two of the three, and is not
    told that a third exists.
    """
    public = await signed(world, tier="client")
    async with await as_person(world, "customer") as conn:
        question = await add_comment(
            conn,
            tenant_id=world.people["customer"],
            team_id=world.team,
            decision_id=public,
            body="Why this option?",
            tier="client",
            kind="question",
        )
    async with await as_person(world, "admin") as conn:
        tid = world.people["admin"]
        await add_comment(
            conn,
            tenant_id=tid,
            team_id=world.team,
            decision_id=public,
            body="It is the only one that meets the hosting constraint.",
            tier="client",
            parent_id=UUID(question["id"]),
        )
        await add_comment(
            conn,
            tenant_id=tid,
            team_id=world.team,
            decision_id=public,
            body="Also it is the only one we have anyone left who can operate.",
            tier="internal",
        )

    async with await as_person(world, "customer") as conn:
        theirs = await read_comments(
            conn, tenant_id=world.people["customer"], team_id=world.team, decision_id=public
        )
    async with await as_person(world, "admin") as conn:
        ours = await read_comments(
            conn, tenant_id=world.people["admin"], team_id=world.team, decision_id=public
        )
    assert len(ours or []) == 3
    assert len(theirs or []) == 2
    assert all("anyone left who can operate" not in c["body"] for c in theirs or [])


async def test_a_comment_cannot_be_less_restricted_than_its_decision(world: World) -> None:
    secret = await signed(world, tier="restricted")
    async with await as_person(world, "owner") as conn:
        made = await add_comment(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            decision_id=secret,
            body="Keep the date quiet.",
            tier="client",
        )
    assert made["tier"] == "restricted"
    assert made["tier_raised_from"] == "client"


async def test_a_reply_cannot_be_less_restricted_than_its_parent(world: World) -> None:
    """Answers quote questions. A public reply to a private question is a leak."""
    public = await signed(world, tier="client")
    async with await as_person(world, "admin") as conn:
        tid = world.people["admin"]
        parent = await add_comment(
            conn,
            tenant_id=tid,
            team_id=world.team,
            decision_id=public,
            body="Internal concern about this one.",
            tier="internal",
        )
        reply = await add_comment(
            conn,
            tenant_id=tid,
            team_id=world.team,
            decision_id=public,
            body="Agreed, and here is why.",
            tier="client",
            parent_id=UUID(parent["id"]),
        )
    assert reply["tier"] == "internal"
    assert reply["tier_raised_from"] == "client"


async def test_you_cannot_comment_your_way_onto_a_decision_you_cannot_see(
    world: World,
) -> None:
    """Guessing an id must not confirm it exists."""
    secret = await signed(world, tier="restricted")
    async with await as_person(world, "customer") as conn:
        with pytest.raises(NotFoundError):
            await add_comment(
                conn,
                tenant_id=world.people["customer"],
                team_id=world.team,
                decision_id=secret,
                body="What is this?",
                tier="client",
            )
    # Same error for an id that is simply not there, so the two are
    # indistinguishable from outside.
    async with await as_person(world, "customer") as conn:
        with pytest.raises(NotFoundError):
            await add_comment(
                conn,
                tenant_id=world.people["customer"],
                team_id=world.team,
                decision_id=uuid4(),
                body="What is this?",
                tier="client",
            )


async def test_the_project_feed_obeys_the_same_two_filters(world: World) -> None:
    """A feed is a list of comments, which is an easy place to forget the join."""
    public = await signed(world, tier="client")
    secret = await signed(world, tier="restricted")
    async with await as_person(world, "admin") as conn:
        tid = world.people["admin"]
        await add_comment(
            conn,
            tenant_id=tid,
            team_id=world.team,
            decision_id=public,
            body="Visible to the client.",
            tier="client",
        )
        await add_comment(
            conn,
            tenant_id=tid,
            team_id=world.team,
            decision_id=secret,
            body="About the decision they cannot see.",
            tier="restricted",
        )

    async with await as_person(world, "customer") as conn:
        feed = await read_recent_comments(
            conn, tenant_id=world.people["customer"], team_id=world.team, limit=50
        )
    bodies = [c["body"] for c in feed or []]
    assert "Visible to the client." in bodies
    assert "About the decision they cannot see." not in bodies


async def test_a_comment_cannot_be_edited_or_deleted(world: World) -> None:
    """Append-only, enforced by the absent grant rather than by convention."""
    import asyncpg  # type: ignore[import-untyped]

    public = await signed(world, tier="client")
    async with await as_person(world, "admin") as conn:
        made = await add_comment(
            conn,
            tenant_id=world.people["admin"],
            team_id=world.team,
            decision_id=public,
            body="Said once.",
            tier="client",
        )
    # One transaction each: the first refusal aborts its transaction, and a
    # second statement on an aborted transaction fails for that reason
    # instead of for the reason under test — which would pass the assertion
    # while proving nothing.
    for sql in (
        "UPDATE decision_comments SET body = 'rewritten' WHERE id = $1",
        "DELETE FROM decision_comments WHERE id = $1",
    ):
        async with await as_person(world, "admin") as conn:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute(sql, UUID(made["id"]))


# ------------------------------------------------------------------- pure


def test_rollup_cannot_widen_what_the_query_narrowed() -> None:
    """The arithmetic sees only what it is handed, so it cannot reach past it."""
    items = [
        {"effort": 5, "status": "done"},
        {"effort": 3, "status": "todo"},
        {"effort": 2, "status": "blocked"},
    ]
    out = _rollup(items)
    assert out["effort_total"] == 10
    assert out["effort_done"] == 5
    assert out["percent_done"] == 50
    assert out["by_status"]["blocked"] == 1


def test_an_empty_project_is_zero_percent_not_undefined() -> None:
    assert _rollup([])["percent_done"] == 0
