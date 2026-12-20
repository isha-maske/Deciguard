"""The gap between the governed store and the ungoverned one.

DeciGuard's leakage result is a statement about `decisions`. `memories` sits
beside it under different rules — membership, not role — so a team-visible
memory reaches every role in the project. The first test here demonstrates
that plainly, because the rest of the file only makes sense once it is on the
record: **the governance layer is bypassable by writing the same sentence to
the other store**, and no amount of work inside the gate changes that.

What this layer adds is not a fix for the memory store. It is:

* a link, so a decision's provenance runs back through its memories;
* a flag at signing, when a decision is narrower than a memory that states it;
* a reverse read that does not leak the decision back out through the memory.

The last one has a subtler rule than the graph did. `read_graph` reports its
withheld counts; `read_memory_decisions` reports nothing, because a count
attached to one named memory would pin a hidden decision to a visible object.

Runs as `mem_app` against real PostgreSQL. Skips when MEM_MCP_TEST_DSN is unset.
"""

from __future__ import annotations

# ruff: noqa: F811
# Fixtures imported into a test module are shadowed by every test's parameter
# of the same name; ruff reads that as redefinition. Standard pytest idiom.
from typing import Any
from uuid import UUID, uuid4

import pytest

from mem_mcp.db import tenant_tx
from mem_mcp.decisions.memories import evaluate_exposure
from mem_mcp.gate import (
    read_decision_memories,
    read_memory_decisions,
    scan_memory_overlap,
)
from mem_mcp.mcp.tools.decision_memories import (
    DecisionMemoriesInput,
    DecisionMemoriesTool,
)
from tests.integration.test_deciguard_governance import (  # noqa: F401
    ROLE_OF,
    World,
    app_pool,
    commit,
    ctx,
    evidence,
    propose,
    retain,
    review,
    rpc_error,
    sign,
    turn_text,
    world,
)

pytestmark = pytest.mark.integration


# `team_members.role` allows only the legacy three. The roles catalog grew to
# seven, and `customer`, `vendor` and `service-bot` have no representation in
# the older table at all — which is a finding in its own right, recorded in the
# fixture below.
_LEGACY_ROLE = {"owner": "admin", "admin": "admin", "member": "member", "viewer": "viewer"}


@pytest.fixture(autouse=True)
async def team_membership(world: World, pg_pool: Any) -> None:
    """Populate `team_members`, which is what memory visibility actually reads.

    The two stores disagree about what "a member of this project" means, and
    the disagreement runs deeper than granularity.

    Decision visibility resolves a role through `team_role_assignments` — what
    `assign_role` writes and the Hard Gate reads — against a catalog of seven
    roles. Memory visibility resolves it through
    `current_user_active_team_ids()`, which reads the older `team_members`
    table, whose CHECK constraint permits exactly `admin`, `member`, `viewer`.

    So `customer`, `vendor` and `service-bot` cannot be written to that table
    at all. Their memory access therefore depends on whether provisioning gave
    them a row under some other name: none, and they silently see no team
    memories; mapped to `viewer`, and they silently see all of them. An access
    model that cannot express a role cannot deliberately deny it either — the
    outcome is decided by a provisioning detail rather than by a policy, and
    neither store's tests would notice if it changed.

    This fixture writes rows only for the four roles that map cleanly, so the
    exposure demonstrated below is the one that is unambiguously real: a
    `viewer`, whose decision ceiling is `client`, reading every team memory.
    """
    async with pg_pool.acquire() as conn, conn.transaction():
        for name, tenant in world.people.items():
            legacy = _LEGACY_ROLE.get(ROLE_OF[name])
            if legacy is None:
                continue
            await conn.execute(
                """
                INSERT INTO team_members (team_id, tenant_id, role, status, added_by_tenant_id)
                VALUES ($1, $2, $3, 'active', $4)
                ON CONFLICT DO NOTHING
                """,
                world.team,
                tenant,
                legacy,
                world.people["owner"],
            )


async def write_memory(
    world: World, *, content: str, visibility: str = "team", team: UUID | None = None
) -> UUID:
    """Insert a memory directly.

    Goes in as the superuser rather than through memory.write, because the
    point here is the *state* the decision layer has to cope with, not the
    path that produced it — and the write tool drags in embeddings, chunking
    and dedupe that have nothing to do with what is under test.
    """
    async with world.admin_pool.acquire() as conn:
        return await conn.fetchval(  # type: ignore[no-any-return]
            """
            INSERT INTO memories
                (tenant_id, team_id, content, content_hash, source_kind, type, visibility)
            VALUES ($1, $2, $3, md5($3), 'claude_chat', 'note', $4)
            RETURNING id
            """,
            world.people["member"],
            team or world.team,
            content,
            visibility,
        )


# ====================================================== the gap itself
async def test_a_memory_reaches_a_role_the_decision_does_not(world: World) -> None:
    """The reason this whole module exists.

    The same sentence, in the two stores, with opposite outcomes. This is not
    a bug in either store — it is what happens when a governed store is added
    beside an ungoverned one and the same agent can write to both.

    Demonstrated with `viewer`: a read-only internal role whose decision
    ceiling is `client`, and which maps cleanly onto the legacy membership
    table the memory RLS reads. See the fixture for why `customer` and
    `vendor` cannot be used to make this point cleanly.
    """
    secret = f"Northwind renewal is in March {uuid4().hex[:6]}"

    # As a restricted decision: the customer cannot read it.
    await commit(
        world,
        "member",
        title=f"Scope cut {uuid4()}",
        choice=secret,
        tier="restricted",
    )
    from mem_mcp.gate import list_decisions

    async with tenant_tx(world.app_pool, world.people["customer"]) as conn:
        visible = await list_decisions(conn, tenant_id=world.people["customer"], team_id=world.team)
    assert secret not in repr(visible), "the governed store holds the line"

    # As a team-visible memory: the viewer reads it.
    await write_memory(world, content=secret, visibility="team")
    async with tenant_tx(world.app_pool, world.people["viewer"]) as conn:
        rows = await conn.fetch(
            "SELECT content FROM memories WHERE team_id = $1 AND content = $2",
            world.team,
            secret,
        )
    assert rows, (
        "a team-visible memory reaches a viewer. The decision store's tier "
        "ceiling does not apply here, which is precisely the exposure the "
        "flag below exists to report."
    )


# ====================================================== the flag
def test_exposure_is_decided_by_tier_and_link_kind() -> None:
    """Pure, so the reviewer sees the same verdict the ledger will record."""
    records_team = [{"kind": "records", "visibility": "team"}]

    # A client-tier decision cannot be narrower than anything.
    assert not evaluate_exposure("client", records_team).flagged
    # Internal and restricted can.
    assert evaluate_exposure("internal", records_team).flagged
    assert evaluate_exposure("restricted", records_team).flagged
    # informed_by is a different sentence; it may legitimately be wider.
    assert not evaluate_exposure(
        "restricted", [{"kind": "informed_by", "visibility": "team"}]
    ).flagged
    # A memory that is not team-visible is not an exposure.
    assert not evaluate_exposure(
        "restricted", [{"kind": "records", "visibility": "public"}]
    ).flagged


async def test_signing_records_that_an_ungoverned_copy_exists(world: World) -> None:
    memory_id = await write_memory(
        world, content="We are cutting the admin console from v1.", visibility="team"
    )
    cand = await propose(
        world,
        "member",
        title=f"Cut the admin console {uuid4()}",
        choice="The admin console ships in v1.1",
        tier="restricted",
        memory_ids=[{"kind": "records", "memory_id": str(memory_id)}],
    )
    await review(world, cand, chosen_tier="restricted")
    done = await sign(world, cand)

    # Advisory, never blocking: the memory already exists, so refusing the
    # signature would remove the governed record and leave the loose one.
    assert done.decision_id is not None
    assert done.exposure_flag is True
    assert "every member of the project" in done.exposure_reason

    async with world.admin_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT exposure_flag, exposure_detail FROM decisions WHERE id = $1",
            done.decision_id,
        )
    assert row["exposure_flag"] is True
    assert row["exposure_detail"]["memories"][0]["visibility"] == "team"


async def test_no_flag_when_nothing_is_wider(world: World) -> None:
    """The control. Without it, a flag hard-coded to True would also pass."""
    memory_id = await write_memory(world, content="Postgres is our main database.")
    cand = await propose(
        world,
        "member",
        title=f"Database choice {uuid4()}",
        tier="restricted",
        # informed_by, not records: this memory fed the decision, it does not
        # restate it.
        memory_ids=[{"kind": "informed_by", "memory_id": str(memory_id)}],
    )
    await review(world, cand, chosen_tier="restricted")
    done = await sign(world, cand)
    assert done.exposure_flag is False


async def test_the_flag_is_visible_to_admins_and_nobody_else(world: World) -> None:
    """It is a list of places the decision has already leaked.

    Useful to an owner; a map for anyone else.
    """
    memory_id = await write_memory(world, content="Leaky note about the console.")
    cand = await propose(
        world,
        "member",
        title=f"Flagged decision {uuid4()}",
        tier="internal",
        memory_ids=[{"kind": "records", "memory_id": str(memory_id)}],
    )
    await review(world, cand, chosen_tier="internal")
    done = await sign(world, cand)

    from mem_mcp.gate import read_decision

    async with tenant_tx(world.app_pool, world.people["owner"]) as conn:
        as_owner = await read_decision(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            decision_id=done.decision_id,
        )
    assert as_owner is not None and as_owner["exposure_flag"] is True

    async with tenant_tx(world.app_pool, world.people["member"]) as conn:
        as_member = await read_decision(
            conn,
            tenant_id=world.people["member"],
            team_id=world.team,
            decision_id=done.decision_id,
        )
    assert as_member is not None
    assert "exposure_flag" not in as_member
    assert "exposure_detail" not in as_member


# ====================================================== reading both ways
async def test_a_decisions_memories_are_gated_on_the_decision(world: World) -> None:
    memory_id = await write_memory(world, content="A note behind a restricted call.")
    cand = await propose(
        world,
        "member",
        title=f"Restricted with provenance {uuid4()}",
        tier="restricted",
        memory_ids=[{"kind": "informed_by", "memory_id": str(memory_id)}],
    )
    await review(world, cand, chosen_tier="restricted")
    done = await sign(world, cand)

    async with tenant_tx(world.app_pool, world.people["owner"]) as conn:
        seen = await read_decision_memories(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            decision_id=done.decision_id,
        )
    assert seen is not None and len(seen) == 1
    assert seen[0]["visibility_at_link"] == "team"

    async with tenant_tx(world.app_pool, world.people["viewer"]) as conn:
        denied = await read_decision_memories(
            conn,
            tenant_id=world.people["viewer"],
            team_id=world.team,
            decision_id=done.decision_id,
        )
    assert denied is None, "a viewer may not read the decision, so not its provenance"


async def test_the_reverse_read_does_not_leak_the_decision_back(world: World) -> None:
    """The subtler rule.

    `read_graph` reports "1 decision withheld" and that is defensible: an
    aggregate over the project says something exists without saying what it
    touches. Here the same disclosure would be attached to a named memory the
    reader can already see — "a decision you may not read governs *this*" —
    and the memory supplies the other half of the answer. So this read says
    nothing at all about what it removed.
    """
    memory_id = await write_memory(world, content="Shared note, visible to the team.")

    open_cand = await propose(
        world,
        "member",
        title=f"Open call {uuid4()}",
        tier="client",
        memory_ids=[{"kind": "informed_by", "memory_id": str(memory_id)}],
    )
    await review(world, open_cand, chosen_tier="client")
    open_id = (await sign(world, open_cand)).decision_id

    secret_cand = await propose(
        world,
        "member",
        title=f"Closed call {uuid4()}",
        tier="restricted",
        memory_ids=[{"kind": "informed_by", "memory_id": str(memory_id)}],
    )
    await review(world, secret_cand, chosen_tier="restricted")
    secret_id = (await sign(world, secret_cand)).decision_id

    async with tenant_tx(world.app_pool, world.people["owner"]) as conn:
        all_of_them = await read_memory_decisions(
            conn, tenant_id=world.people["owner"], team_id=world.team, memory_id=memory_id
        )
    assert all_of_them is not None
    assert {d["id"] for d in all_of_them} == {str(open_id), str(secret_id)}

    async with tenant_tx(world.app_pool, world.people["viewer"]) as conn:
        as_viewer = await read_memory_decisions(
            conn, tenant_id=world.people["viewer"], team_id=world.team, memory_id=memory_id
        )
    assert as_viewer is not None
    assert {d["id"] for d in as_viewer} == {str(open_id)}
    assert str(secret_id) not in repr(as_viewer)

    # Nothing in the shape of the answer says the other decision is there.
    # The reply is a bare list, with no envelope for a count to live in --
    # unlike read_graph, which returns {"nodes": ..., "withheld": {...}}.
    assert isinstance(as_viewer, list)
    for row in as_viewer:
        # `fields_withheld` is a different thing and is allowed: it reports
        # which COLUMNS of a decision the reader can already see were removed.
        # It names no other decision. What must not appear is any count of
        # hidden rows, which would tie this memory to a record the reader is
        # not allowed to know exists.
        assert set(row) & {"rows_withheld", "decisions_withheld", "withheld"} == set()


# ====================================================== the overlap scan
async def test_the_scan_finds_an_undeclared_copy_and_only_signers_may_run_it(
    world: World,
) -> None:
    """The declared case is the easy one; this is for the memory nobody cited.

    Full-text, not embeddings, on purpose: the gate performs no model
    inference, and a similarity score cannot be recomputed by hand from the
    row the way lexical overlap can.
    """
    await write_memory(
        world,
        content=(
            "The admin console will be dropped from the first release because "
            "the Northwind renewal falls in March."
        ),
    )
    text = "Cut the admin console from the first release ahead of the Northwind renewal"

    async with tenant_tx(world.app_pool, world.people["admin"]) as conn:
        hits = await scan_memory_overlap(
            conn, tenant_id=world.people["admin"], team_id=world.team, text=text
        )
    assert hits, "a signer reviewing this decision should be shown the loose memory"
    assert any("admin console" in h["excerpt"] for h in hits)

    # A member may propose but not sign, so the review aid is not theirs.
    async with tenant_tx(world.app_pool, world.people["member"]) as conn:
        refused = await scan_memory_overlap(
            conn, tenant_id=world.people["member"], team_id=world.team, text=text
        )
    assert refused is None


async def test_the_scan_query_survives_hostile_text(world: World) -> None:
    """Tokens are stripped to [a-z0-9] before they reach to_tsquery.

    Without that, text taken from a conversation — which is what this is —
    would be raw tsquery syntax, and `!` or `:*` or an unbalanced paren is a
    500 at best. A capture pipeline whose input is user-controlled has to
    assume the input is adversarial, because prompt injection is the rule
    floor this architecture already assumes elsewhere.
    """
    async with tenant_tx(world.app_pool, world.people["admin"]) as conn:
        for nasty in ("!!! & | ( ) :*", "'; DROP TABLE memories; --", "<<>> ???", "   "):
            out = await scan_memory_overlap(
                conn, tenant_id=world.people["admin"], team_id=world.team, text=nasty
            )
            assert out == [] or isinstance(out, list)

    async with world.admin_pool.acquire() as conn:
        still_there = await conn.fetchval("SELECT to_regclass('public.memories')")
    assert still_there is not None


async def test_the_tool_requires_exactly_one_focus(world: World) -> None:
    with pytest.raises(ValueError):
        DecisionMemoriesInput(team_id=world.team)
    with pytest.raises(ValueError):
        DecisionMemoriesInput(team_id=world.team, decision_id=uuid4(), memory_id=uuid4())


async def test_the_tool_is_opaque_about_a_project_you_are_not_in(world: World) -> None:
    err = await rpc_error(
        DecisionMemoriesTool()(
            ctx(world, "outsider"),
            DecisionMemoriesInput(team_id=world.team, memory_id=uuid4()),
        )
    )
    assert err.data["code"] == "not_found"


async def test_a_deleted_memory_leaves_the_link_and_says_so(world: World) -> None:
    """Provenance must survive the thing it points at.

    If a deleted memory silently vanished from the decision's provenance, a
    decision would quietly become better-evidenced over time than it was when
    signed.
    """
    memory_id = await write_memory(world, content="A note that will not last.")
    cand = await propose(
        world,
        "member",
        title=f"Outlives its sources {uuid4()}",
        memory_ids=[{"kind": "informed_by", "memory_id": str(memory_id)}],
    )
    await review(world, cand)
    done = await sign(world, cand)

    async with world.admin_pool.acquire() as conn:
        await conn.execute("UPDATE memories SET deleted_at = now() WHERE id = $1", memory_id)

    async with tenant_tx(world.app_pool, world.people["owner"]) as conn:
        seen: Any = await read_decision_memories(
            conn,
            tenant_id=world.people["owner"],
            team_id=world.team,
            decision_id=done.decision_id,
        )
    assert len(seen) == 1
    assert seen[0]["unavailable"] is True
    assert seen[0]["excerpt"] is None
    # The visibility it had when the decision was signed is still on record.
    assert seen[0]["visibility_at_link"] == "team"
