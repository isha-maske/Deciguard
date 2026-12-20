"""Capture from a chat, and the graph over what was captured.

Two claims are under test, and both are extensions of the one the governance
suite already makes (0% leakage across the role-by-field matrix):

**I11 — evidence is verified at write time.** A quote that is not in the
retained turn is refused, so an agent cannot enter a fabrication into the
record even with a signature behind it. This is what gives P6 ("the AI is a
productivity component, not a trust component") something enforceable: the
model's judgement is accepted, its quotations are checked.

**I12 — an edge is visible only when both of its endpoints are.** A graph
leaks in a way a list cannot: drawing an edge from a visible decision to a
hidden one reveals that the hidden one exists, roughly when it was signed and
what it sits next to. The row filter removed the node; a naive edge would put
back its silhouette.

The world, the roles and the helpers come from the governance suite so that
both files are describing the same project rather than two similar ones. If
that import ever breaks, these tests should be read against a world that has
drifted, not fixed by copying the fixture.

Runs as ``mem_app`` against real PostgreSQL. Skips when MEM_MCP_TEST_DSN is
unset (see tests/conftest.py).
"""

from __future__ import annotations

# ruff: noqa: F811
# A fixture imported into a test module is then shadowed by the parameter of
# every test that requests it, which ruff reads as eighteen redefinitions. It
# is the standard pytest idiom, so the rule is turned off for this file rather
# than suppressed eighteen times at the call sites.
from typing import Any
from uuid import UUID, uuid4

import pytest

from mem_mcp.capture.evidence import turn_hash
from mem_mcp.mcp.tools.conversation_ingest import (
    ConversationIngestInput,
    ConversationIngestTool,
)
from mem_mcp.mcp.tools.decision_graph import DecisionGraphInput, DecisionGraphTool
from mem_mcp.mcp.tools.decision_link import DecisionLinkInput, DecisionLinkTool
from mem_mcp.mcp.tools.decision_propose import DecisionProposeInput, DecisionProposeTool
from mem_mcp.mcp.tools.decision_queue import DecisionQueueInput, DecisionQueueTool

# Fixtures and helpers are shared on purpose — see the module docstring.
from tests.integration.test_deciguard_governance import (  # noqa: F401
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


# ------------------------------------------------------------------ helpers
async def ingest(
    w: World, who: str, convo: str, turns: list[tuple[int, str]], team: UUID | None = None
) -> Any:
    return await ConversationIngestTool()(
        ctx(w, who),
        ConversationIngestInput(
            team_id=team or w.team,
            conversation_id=convo,
            turns=[{"turn_index": i, "speaker": "user", "text": t} for i, t in turns],
        ),
    )


async def graph(w: World, who: str, **over: Any) -> Any:
    out = await DecisionGraphTool()(ctx(w, who), DecisionGraphInput(team_id=w.team, **over))
    return out.graph  # type: ignore[attr-defined]


# ====================================================================== I11
async def test_the_server_hashes_the_turn_because_the_agent_cannot(world: World) -> None:
    """The whole reason conversation_ingest exists.

    ``turn_hash`` is a precondition of ``decision_propose`` and a language
    model cannot compute SHA-256. Before this tool the capture path was
    unusable by its own intended caller: an agent could only invent a
    64-character string, which verifies against nothing.
    """
    text = "Right, we'll use Postgres with pgvector and self-host it."
    out = await ingest(world, "member", "chat-a", [(0, text)])
    assert out.turns[0].turn_hash == turn_hash(text)
    assert out.turns[0].created is True

    # Idempotent on identical text: an agent re-sending a window it already
    # sent must not be punished for it.
    again = await ingest(world, "member", "chat-a", [(0, text)])
    assert again.turns[0].created is False
    assert again.turns[0].turn_hash == turn_hash(text)


async def test_a_retained_turn_cannot_be_rewritten(world: World) -> None:
    """Append-only, and strictly.

    A transcript that can be edited after a decision cites it is not evidence.
    It is a place to put whichever version of events makes the signature look
    justified, which is worse than having no transcript at all — it carries
    the authority of a record without the properties of one.
    """
    await ingest(world, "member", "chat-b", [(0, "We will use Postgres.")])
    err = await rpc_error(ingest(world, "member", "chat-b", [(0, "We will use MySQL.")]))
    assert "append-only" in str(err.message)

    async with world.admin_pool.acquire() as conn:
        kept = await conn.fetchval(
            "SELECT text FROM conversation_turns "
            "WHERE team_id = $1 AND conversation_id = 'chat-b' AND turn_index = 0",
            world.team,
        )
    assert kept == "We will use Postgres."


async def test_a_fabricated_quote_is_refused(world: World) -> None:
    """The fabrication case, and the one that matters most.

    The quote below is a perfectly reasonable summary of the turn. It is also
    not in it. A reviewer reading it beside the decision would have no way to
    tell — which is exactly why the server checks instead of the reviewer.
    """
    text = "I think we should use Postgres, mainly for pgvector."
    await ingest(world, "member", "chat-c", [(0, text)])

    err = await rpc_error(
        DecisionProposeTool()(
            ctx(world, "member"),
            DecisionProposeInput(
                team_id=world.team,
                title="Database choice",
                choice="PostgreSQL",
                evidence=[
                    {
                        "quote": "we should use Postgres because of pgvector",  # paraphrase
                        "conversation_id": "chat-c",
                        "turn_index": 0,
                        "turn_hash": turn_hash(text),
                    }
                ],
            ),
        )
    )
    assert err.data["code"] == "unverified_evidence"
    (verdict,) = err.data["verdicts"]
    # The reason is specific enough for an agent to correct itself without a
    # human: "you paraphrased" is actionable, "invalid request" is not.
    assert verdict["reason"] == "quote_not_in_turn"

    async with world.admin_pool.acquire() as conn:
        staged = await conn.fetchval(
            "SELECT count(*) FROM decision_candidates WHERE team_id = $1", world.team
        )
    assert staged == 0, "a refused proposal must leave nothing behind"


async def test_a_quote_with_no_retained_turn_is_refused(world: World) -> None:
    """Uncheckable is not the same as false — and is still refused.

    Accepting it would make "verified" mean "verified, or nobody looked",
    which is the state the system was in before any of this existed.
    """
    err = await rpc_error(
        DecisionProposeTool()(
            ctx(world, "member"),
            DecisionProposeInput(
                team_id=world.team,
                title="Database choice",
                choice="PostgreSQL",
                evidence=[
                    {
                        "quote": "anything at all",
                        "conversation_id": "a-conversation-nobody-ingested",
                        "turn_index": 0,
                        "turn_hash": turn_hash("anything at all"),
                    }
                ],
            ),
        )
    )
    assert err.data["verdicts"][0]["reason"] == "not_retained"


async def test_a_truthful_quote_passes(world: World) -> None:
    """The control. Without it the three tests above would also pass if
    propose() simply always refused."""
    text = "Right, let's commit to Postgres for the decision store."
    await ingest(world, "member", "chat-d", [(0, text)])
    out = await DecisionProposeTool()(
        ctx(world, "member"),
        DecisionProposeInput(
            team_id=world.team,
            title="Decision store",
            choice="PostgreSQL",
            evidence=[
                {
                    "quote": "commit to Postgres for the decision store",
                    "conversation_id": "chat-d",
                    "turn_index": 0,
                    "turn_hash": turn_hash(text),
                }
            ],
        ),
    )
    assert out.evidence_verified is True


# ====================================================================== I12
@pytest.fixture
async def two_linked(world: World) -> dict[str, UUID]:
    """A client-visible decision that depends on a restricted one.

    The shape that leaks: a viewer may read the first and must not learn that
    the second exists.
    """
    base = await commit(
        world,
        "member",
        title=f"Host everything on client infrastructure {uuid4()}",
        choice="Self-host on the client's own hardware",
        constraints=["Client requires self-hosting"],
        tier="restricted",
    )
    top = await propose(
        world,
        "member",
        title=f"Use PostgreSQL with pgvector {uuid4()}",
        choice="PostgreSQL 16 with pgvector",
        constraints=["Client requires self-hosting"],
        tier="client",
        links=[{"kind": "DEPENDS_ON", "decision_id": str(base)}],
    )
    await review(world, top, chosen_tier="client")
    done = await sign(world, top)
    return {"base": base, "top": done.decision_id}


async def test_an_edge_to_an_invisible_decision_is_not_drawn(
    world: World, two_linked: dict[str, UUID]
) -> None:
    owner_graph = await graph(world, "owner")
    ids = {n["id"] for n in owner_graph["nodes"]}
    assert {str(two_linked["base"]), str(two_linked["top"])} <= ids
    assert any(
        e["from"] == str(two_linked["top"]) and e["to"] == str(two_linked["base"])
        for e in owner_graph["edges"]
    ), "the owner should see the edge; otherwise the viewer test below proves nothing"

    viewer_graph = await graph(world, "viewer")
    viewer_ids = {n["id"] for n in viewer_graph["nodes"]}
    assert str(two_linked["top"]) in viewer_ids
    assert str(two_linked["base"]) not in viewer_ids

    # The claim.
    assert viewer_graph["edges"] == []
    # And the restricted id must not appear anywhere in the payload — not in
    # an edge, not in a constraint's decision list, not in a "superseded_by".
    blob = repr(viewer_graph)
    assert str(two_linked["base"]) not in blob

    # Withholding is stated rather than hidden. A viewer who knows one
    # decision and one link are out of reach can go and ask; a viewer shown a
    # tidy complete-looking graph cannot.
    assert viewer_graph["withheld"]["edges"] >= 1
    assert viewer_graph["withheld"]["rows"] >= 1


async def test_the_edge_filter_itself_removes_the_edge(
    world: World, two_linked: dict[str, UUID]
) -> None:
    """The tier guard on edges, tested where it actually lives.

    ``read_graph`` also trims edges whose endpoints fell outside the node
    page, and that trim removes an above-ceiling endpoint as a side effect.
    So the test above would stay green with the SQL join deleted: it proves
    the payload is clean, not that the gate is what cleaned it. Deleting a
    guard and watching nothing fail is how a guard quietly stops existing.

    This calls the filter directly, where only the join can save it.
    """
    from mem_mcp.db import tenant_tx
    from mem_mcp.gate.graph_read import _edges

    async with tenant_tx(world.app_pool, world.people["viewer"]) as conn:
        edges, withheld = await _edges(conn, world.team, ["client"])
    assert edges == []
    assert withheld >= 1

    async with tenant_tx(world.app_pool, world.people["owner"]) as conn:
        owner_edges, owner_withheld = await _edges(
            conn, world.team, ["client", "internal", "restricted"]
        )
    # The control: the edge is real, so the empty list above is the filter
    # working rather than there being nothing to filter.
    assert any(
        e["from"] == str(two_linked["top"]) and e["to"] == str(two_linked["base"])
        for e in owner_edges
    )
    assert owner_withheld == 0


async def test_a_constraint_is_invisible_when_its_decisions_are(world: World) -> None:
    """Reachability must not become a side channel.

    A constraint is a node reachable from the decisions it shaped. If that
    reachability ignored tiers, a client could read the constraints of
    restricted work by walking in from the constraint side — which is the row
    filter defeated by a change of direction.
    """
    await commit(
        world,
        "member",
        title=f"Acquisition timing {uuid4()}",
        choice="Close in Q3",
        constraints=["Acquisition of Northwind must close before launch"],
        tier="restricted",
    )
    owner_graph = await graph(world, "owner")
    assert any("Northwind" in c["label"] for c in owner_graph["constraints"])

    viewer_graph = await graph(world, "viewer")
    assert all("Northwind" not in c["label"] for c in viewer_graph["constraints"])
    assert "Northwind" not in repr(viewer_graph)


async def test_a_withheld_constraints_field_is_not_reachable_through_the_graph(
    world: World,
) -> None:
    """The column filter has to follow the data into derived structure.

    Here the decision itself is client-visible but its ``constraints`` field
    is raised to restricted. The row survives the row filter, so a constraint
    node hanging off it would be reachable — and would hand over precisely the
    column the tier filter just removed. Field tiers are not a property of one
    SELECT; they are a property of the field.
    """
    cand = await propose(
        world,
        "member",
        title=f"Pricing approach {uuid4()}",
        choice="Per-seat pricing",
        constraints=["Undercut Contoso's list price"],
        tier="client",
        field_tiers={"constraints": "restricted"},
    )
    await review(world, cand, chosen_tier="client", field_tiers={"constraints": "restricted"})
    await sign(world, cand)

    viewer_graph = await graph(world, "viewer")
    assert all("Contoso" not in c["label"] for c in viewer_graph["constraints"])
    assert "Contoso" not in repr(viewer_graph)

    # The decision itself is still visible — this is a column removal, not a
    # row removal, and conflating the two would be its own kind of wrong.
    titles = [n.get("title") for n in viewer_graph["nodes"]]
    assert any(t and "Pricing approach" in t for t in titles)
    withheld = next(
        n["fields_withheld"]
        for n in viewer_graph["nodes"]
        if n.get("title") and "Pricing" in n["title"]
    )
    assert "constraints" in withheld


async def test_a_constraint_answers_what_else_it_shaped(world: World) -> None:
    """The question that justifies promoting constraints to nodes."""
    shared = "Must run inside the client's VPC"
    first = await commit(
        world, "member", title=f"Database host {uuid4()}", constraints=[shared], tier="internal"
    )
    second = await commit(
        world, "member", title=f"Queue host {uuid4()}", constraints=[shared], tier="internal"
    )

    owner_graph = await graph(world, "owner")
    node = next(c for c in owner_graph["constraints"] if c["label"] == shared)
    assert node["degree"] == 2

    impact = await graph(world, "owner", constraint_id=UUID(node["id"]))
    assert {d["id"] for d in impact["decisions"]} == {str(first), str(second)}


async def test_degree_counts_only_what_the_reader_can_see(world: World) -> None:
    """A count is a disclosure too.

    "This constraint shaped 3 decisions" shown to someone who can see 1 of
    them is a leak with a number on it: it says two more exist.
    """
    shared = f"Fixed budget of {uuid4()}"
    await commit(
        world, "member", title=f"Open choice {uuid4()}", constraints=[shared], tier="client"
    )
    await commit(
        world, "member", title=f"Hidden A {uuid4()}", constraints=[shared], tier="restricted"
    )
    await commit(
        world, "member", title=f"Hidden B {uuid4()}", constraints=[shared], tier="restricted"
    )

    owner_node = next(
        c for c in (await graph(world, "owner"))["constraints"] if c["label"] == shared
    )
    assert owner_node["degree"] == 3

    viewer_node = next(
        c for c in (await graph(world, "viewer"))["constraints"] if c["label"] == shared
    )
    assert viewer_node["degree"] == 1
    assert len(viewer_node["decision_ids"]) == 1


# ------------------------------------------------------------------ writing edges
async def test_an_agent_proposes_edges_and_never_writes_one(world: World) -> None:
    """Same rule as decisions, for the same reason.

    A reviewer who trusts the graph stops reading at the edges, so an edge
    carries the weight of the decisions it joins. The service-bot role may put
    one in a proposal; it may not create one.
    """
    a = await commit(world, "member", title=f"Edge target {uuid4()}")
    b = await commit(world, "member", title=f"Edge source {uuid4()}")

    err = await rpc_error(
        DecisionLinkTool()(
            ctx(world, "bot"),
            DecisionLinkInput(
                team_id=world.team, decision_id=b, related_decision_id=a, kind="DEPENDS_ON"
            ),
        )
    )
    assert err.data["code"] == "permission_denied"

    out = await DecisionLinkTool()(
        ctx(world, "admin"),
        DecisionLinkInput(
            team_id=world.team, decision_id=b, related_decision_id=a, kind="DEPENDS_ON"
        ),
    )
    assert out.created is True


async def test_a_dependency_cycle_is_refused(world: World) -> None:
    a = await commit(world, "member", title=f"Cycle A {uuid4()}")
    b = await commit(world, "member", title=f"Cycle B {uuid4()}")
    await DecisionLinkTool()(
        ctx(world, "admin"),
        DecisionLinkInput(
            team_id=world.team, decision_id=b, related_decision_id=a, kind="DEPENDS_ON"
        ),
    )
    err = await rpc_error(
        DecisionLinkTool()(
            ctx(world, "admin"),
            DecisionLinkInput(
                team_id=world.team, decision_id=a, related_decision_id=b, kind="DEPENDS_ON"
            ),
        )
    )
    assert "cycle" in str(err.message)


async def test_an_edge_cannot_reach_into_another_project(world: World) -> None:
    here = await commit(world, "member", title=f"Local {uuid4()}")
    # Signed by hand rather than through commit(): that helper reviews and
    # signs as "admin", and the point of world.team2 is that admin is only a
    # viewer there. A role is per project, which is the rule this test leans on.
    other = await propose(world, "owner", team=world.team2, title=f"Elsewhere {uuid4()}")
    await review(world, other, who="owner")
    there = (await sign(world, other, who="owner")).decision_id
    err = await rpc_error(
        DecisionLinkTool()(
            ctx(world, "admin"),
            DecisionLinkInput(
                team_id=world.team, decision_id=here, related_decision_id=there, kind="REFINES"
            ),
        )
    )
    assert "this project" in str(err.message)


async def test_a_proposed_link_is_created_by_the_signature(world: World) -> None:
    target = await commit(world, "member", title=f"Foundation {uuid4()}")
    cand = await propose(
        world,
        "member",
        title=f"Built on top {uuid4()}",
        links=[{"kind": "REFINES", "decision_id": str(target)}],
    )

    async with world.admin_pool.acquire() as conn:
        before = await conn.fetchval(
            "SELECT count(*) FROM decision_edges WHERE team_id = $1 AND kind = 'REFINES'",
            world.team,
        )
    assert before == 0, "proposing must not create an edge"

    await review(world, cand)
    done = await sign(world, cand)
    assert any(link["kind"] == "REFINES" and link["created"] for link in done.links)

    async with world.admin_pool.acquire() as conn:
        after = await conn.fetchval(
            "SELECT count(*) FROM decision_edges WHERE team_id = $1 AND kind = 'REFINES'",
            world.team,
        )
    assert after == 1


# ------------------------------------------------------------------ the queue
async def test_the_queue_shows_your_own_drafts_and_a_signers_shows_everyone(
    world: World,
) -> None:
    mine = await propose(world, "member", title=f"Member draft {uuid4()}")
    theirs = await propose(world, "member2", title=f"Other member draft {uuid4()}")

    member_view = await DecisionQueueTool()(
        ctx(world, "member"), DecisionQueueInput(team_id=world.team)
    )
    seen = {c["id"] for c in member_view.candidates}
    assert str(mine) in seen
    assert str(theirs) not in seen
    assert member_view.viewer_may_sign is False

    admin_view = await DecisionQueueTool()(
        ctx(world, "admin"), DecisionQueueInput(team_id=world.team)
    )
    seen_by_admin = {c["id"] for c in admin_view.candidates}
    assert {str(mine), str(theirs)} <= seen_by_admin
    assert admin_view.viewer_may_sign is True


async def test_an_outsider_gets_the_same_answer_for_the_graph_as_for_everything_else(
    world: World,
) -> None:
    await commit(world, "member", title=f"Something {uuid4()}")
    err = await rpc_error(
        DecisionGraphTool()(ctx(world, "outsider"), DecisionGraphInput(team_id=world.team))
    )
    assert err.data["code"] == "not_found"


async def test_every_graph_read_is_logged_with_what_was_withheld(world: World) -> None:
    await commit(world, "member", title=f"Logged {uuid4()}", tier="restricted")
    await graph(world, "viewer")
    async with world.admin_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT action, role_key, tier_ceiling, rows_withheld FROM decision_access_log "
            "WHERE team_id = $1 AND action = 'graph' ORDER BY at DESC LIMIT 1",
            world.team,
        )
    assert row["role_key"] == "viewer"
    assert row["tier_ceiling"] == "client"
    assert row["rows_withheld"] >= 1
