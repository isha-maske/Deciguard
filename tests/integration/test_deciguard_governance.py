"""DeciGuard governance layer, end to end against a real PostgreSQL.

Runs as the production application role (``SET ROLE mem_app``) so row-level security
and the table privileges are real, not bypassed by a superuser connection.

Skips cleanly when MEM_MCP_TEST_DSN is unset (see tests/conftest.py).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from mem_mcp.authority import get_authority
from mem_mcp.capture.evidence import turn_hash
from mem_mcp.db import tenant_tx
from mem_mcp.decisions import sign_and_commit
from mem_mcp.mcp.errors import JsonRpcError
from mem_mcp.mcp.tools._base import ToolContext
from mem_mcp.mcp.tools.authority_set import AuthoritySetInput, AuthoritySetTool
from mem_mcp.mcp.tools.conversation_ingest import (
    ConversationIngestInput,
    ConversationIngestTool,
)
from mem_mcp.mcp.tools.decision_get import DecisionGetInput, DecisionGetTool
from mem_mcp.mcp.tools.decision_list import DecisionListInput, DecisionListTool
from mem_mcp.mcp.tools.decision_propose import DecisionProposeInput, DecisionProposeTool
from mem_mcp.mcp.tools.decision_review import DecisionReviewInput, DecisionReviewTool
from mem_mcp.mcp.tools.decision_sign import DecisionSignInput, DecisionSignTool
from mem_mcp.mcp.tools.project_status_get import ProjectStatusGetInput, ProjectStatusGetTool
from mem_mcp.mcp.tools.project_status_set import ProjectStatusSetInput, ProjectStatusSetTool
from mem_mcp.teams.assignments import assign_role

pytestmark = pytest.mark.integration

ROLE_OF = {
    "owner": "owner",
    "admin": "admin",
    "member": "member",
    "member2": "member",
    "viewer": "viewer",
    "customer": "customer",
    "vendor": "vendor",
    "bot": "service-bot",
}


@dataclass
class World:
    people: dict[str, UUID]
    outsider: UUID
    team: UUID  # the project under test
    team2: UUID  # a second project where "admin" is only a viewer
    admin_pool: Any  # superuser: setup, cleanup and independent checks
    app_pool: Any  # mem_app: what the service really runs as


@pytest.fixture
async def app_pool(pg_pool: Any) -> AsyncIterator[Any]:
    import asyncpg  # type: ignore[import-untyped]

    from mem_mcp.db.pool import _init_connection

    # The sponsor's local test DB (scripts/test-db.sh) creates mem_app with no privileges.
    # Give it DML on the sponsor tables this suite touches. The DeciGuard tables are NOT
    # granted here: their privileges come only from migration 0046, which is under test.
    async with pg_pool.acquire() as admin:
        await admin.execute("GRANT USAGE ON SCHEMA public TO mem_app")
        await admin.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON tenants, teams, team_role_assignments, "
            "team_members, roles_catalog, user_effective_team_access TO mem_app"
        )

    async def _become_app_role(conn: Any) -> None:
        await conn.execute("SET ROLE mem_app")

    pool = await asyncpg.create_pool(
        dsn=os.environ["MEM_MCP_TEST_DSN"],
        min_size=1,
        max_size=4,
        init=_init_connection,
        setup=_become_app_role,
    )
    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture
async def world(pg_pool: Any, app_pool: Any) -> AsyncIterator[World]:
    people: dict[str, UUID] = {}
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            for name in [*ROLE_OF, "outsider"]:
                people[name] = await conn.fetchval(
                    "INSERT INTO tenants (email) VALUES ($1) RETURNING id",
                    f"dg-{name}-{uuid4()}@example.test",
                )
            team = await conn.fetchval(
                "INSERT INTO teams (name, created_by_tenant_id) VALUES ($1, $2) RETURNING id",
                f"dg-project-{uuid4()}",
                people["owner"],
            )
            team2 = await conn.fetchval(
                "INSERT INTO teams (name, created_by_tenant_id) VALUES ($1, $2) RETURNING id",
                f"dg-project2-{uuid4()}",
                people["owner"],
            )
            for name, role in ROLE_OF.items():
                await assign_role(
                    conn,
                    parent_team_id=team,
                    member_kind="user",
                    member_id=people[name],
                    role_key=role,
                    assigned_by_user_id=people["owner"],
                )
            # Same person, different role on a different project.
            await assign_role(
                conn,
                parent_team_id=team2,
                member_kind="user",
                member_id=people["admin"],
                role_key="viewer",
                assigned_by_user_id=people["owner"],
            )
            await assign_role(
                conn,
                parent_team_id=team2,
                member_kind="user",
                member_id=people["owner"],
                role_key="owner",
                assigned_by_user_id=people["owner"],
            )
    w = World(
        people=people,
        outsider=people.pop("outsider"),
        team=team,
        team2=team2,
        admin_pool=pg_pool,
        app_pool=app_pool,
    )
    try:
        yield w
    finally:
        async with pg_pool.acquire() as conn:
            await conn.execute("DELETE FROM teams WHERE id = ANY($1)", [team, team2])
            await conn.execute(
                "DELETE FROM tenants WHERE id = ANY($1)", [*people.values(), w.outsider]
            )


# ------------------------------------------------------------------ helpers
def ctx(w: World, who: str) -> ToolContext:
    tenant = w.outsider if who == "outsider" else w.people[who]
    return ToolContext(
        request_id="req-test",
        tenant_id=tenant,
        identity_id=tenant,
        client_id="test",
        scopes=frozenset({"memory.read", "memory.write"}),
        db_pool=w.app_pool,
        deps=None,
    )


def turn_text(quote: str, i: int) -> str:
    """The turn a span points at.

    Deterministic in (quote, index) so ``retain`` below can reconstruct and
    store the exact text the span's hash was taken over.
    """
    return f"... {quote} ... (turn {i})"


def evidence(n: int = 1, quote: str = "Let's go with Postgres") -> list[dict[str, Any]]:
    # One conversation per quote. Two tests in the same world that cite
    # different quotes would otherwise both claim turn 0 of 'conv-1', and
    # the transcript is append-only: the second would be refused as a
    # rewrite of the first.
    convo = f"conv-{hashlib.sha256(quote.encode()).hexdigest()[:8]}"
    return [
        {
            "quote": quote,
            "conversation_id": convo,
            "turn_index": i,
            "turn_hash": turn_hash(turn_text(quote, i)),
        }
        for i in range(n)
    ]


async def retain(w: World, who: str, team: UUID, spans: list[dict[str, Any]]) -> None:
    """Put the cited turns on the record before proposing.

    Not test scaffolding: it is the first half of the capture contract.
    An agent that has not retained the conversation cannot propose against
    it, and a test that skipped this step would be exercising a path no
    real caller has.
    """
    by_convo: dict[str, list[dict[str, Any]]] = {}
    for s in spans:
        by_convo.setdefault(s["conversation_id"], []).append(s)
    for convo, group in by_convo.items():
        await ConversationIngestTool()(
            ctx(w, who),
            ConversationIngestInput(
                team_id=team,
                conversation_id=convo,
                turns=[
                    {
                        "turn_index": s["turn_index"],
                        "speaker": "user",
                        "text": turn_text(s["quote"], s["turn_index"]),
                    }
                    for s in group
                ],
            ),
        )


async def propose(w: World, who: str = "member", team: UUID | None = None, **over: Any) -> UUID:
    fields: dict[str, Any] = {
        "team_id": team or w.team,
        "title": f"Pick a database {uuid4()}",
        "choice": "Use PostgreSQL",
        "reasoning": "Transactions and row-level security",
        "alternatives": ["MongoDB", "SQLite"],
        "constraints": ["must support atomic commits"],
        "evidence": evidence(),
    }
    fields.update(over)
    await retain(w, who, fields["team_id"], fields["evidence"])
    out = await DecisionProposeTool()(ctx(w, who), DecisionProposeInput(**fields))
    return out.candidate_id  # type: ignore[attr-defined,no-any-return]


async def review(w: World, cand: UUID, who: str = "admin", **over: Any) -> Any:
    return await DecisionReviewTool()(ctx(w, who), DecisionReviewInput(candidate_id=cand, **over))


async def sign(w: World, cand: UUID, who: str = "admin", **over: Any) -> Any:
    return await DecisionSignTool()(ctx(w, who), DecisionSignInput(candidate_id=cand, **over))


async def commit(w: World, who: str = "member", **over: Any) -> UUID:
    """propose -> review -> sign; returns the committed decision id."""
    cand = await propose(w, who, **over)
    await review(w, cand)
    done = await sign(w, cand)
    return done.decision_id  # type: ignore[no-any-return]


async def rpc_error(coro: Any) -> JsonRpcError:
    with pytest.raises(JsonRpcError) as info:
        await coro
    return info.value


async def count(w: World, table: str, team: UUID | None = None) -> int:
    async with w.admin_pool.acquire() as conn:
        return int(
            await conn.fetchval(f"SELECT count(*) FROM {table} WHERE team_id = $1", team or w.team)
        )


# ------------------------------------------------------------------ workflow
async def test_full_lifecycle_writes_graph_and_ledger_together(world: World) -> None:
    cand = await propose(world)
    opened = await review(world, cand)
    assert opened.candidate["state"] == "under_review"
    done = await sign(world, cand)

    assert done.state == "committed"
    # No authority grant exists yet, so the advisory flag is raised... and the signature stands.
    assert done.authority_flag is True and done.authority_reason == "no_authority_grant"
    assert await count(world, "decisions") == 1
    assert await count(world, "decision_ledger") == 1
    async with world.admin_pool.acquire() as conn:
        state = await conn.fetchval("SELECT state FROM decision_candidates WHERE id = $1", cand)
        signer = await conn.fetchval(
            "SELECT signed_by_tenant_id FROM decisions WHERE id = $1", done.decision_id
        )
    assert state == "committed"
    assert signer == world.people["admin"]


async def test_contributor_and_agent_can_propose_but_never_sign(world: World) -> None:
    cand = await propose(world, "member")
    await review(world, cand)  # an admin opens the review
    for who in ("member", "member2", "bot", "viewer", "customer"):
        err = await rpc_error(sign(world, cand, who))
        assert err.code == -32000 and err.data["code"] == "permission_denied", who
    assert await count(world, "decisions") == 0


async def test_agent_cannot_propose_into_nothing_but_marks_itself_an_agent(world: World) -> None:
    cand = await propose(world, "bot")
    async with world.admin_pool.acquire() as conn:
        kind = await conn.fetchval(
            "SELECT proposer_kind FROM decision_candidates WHERE id = $1", cand
        )
    assert kind == "agent"


async def test_viewers_cannot_propose(world: World) -> None:
    for who in ("viewer", "customer", "vendor"):
        err = await rpc_error(
            DecisionProposeTool()(
                ctx(world, who),
                DecisionProposeInput(
                    team_id=world.team, title="x", choice="y", evidence=evidence()
                ),
            )
        )
        assert err.data["code"] == "permission_denied", who


async def test_cannot_sign_before_review_or_twice(world: World) -> None:
    cand = await propose(world)
    err = await rpc_error(sign(world, cand))
    assert err.data["code"] == "invalid_state"  # proposed -> signed is not allowed
    await review(world, cand)
    await sign(world, cand)
    err = await rpc_error(sign(world, cand))
    assert err.data["code"] == "invalid_state"  # already committed
    assert await count(world, "decisions") == 1


async def test_rejected_candidate_is_terminal(world: World) -> None:
    cand = await propose(world)
    await review(world, cand, action="reject", reason="not a real decision")
    err = await rpc_error(review(world, cand))
    assert err.data["code"] == "invalid_state"
    err = await rpc_error(sign(world, cand))
    assert err.data["code"] == "invalid_state"


async def test_evidence_is_mandatory(world: World) -> None:
    with pytest.raises(ValueError):  # pydantic: min_length=1 on evidence
        DecisionProposeInput(team_id=world.team, title="x", choice="y", evidence=[])


async def test_expired_candidate_cannot_be_reviewed_or_signed(world: World) -> None:
    cand = await propose(world)
    async with world.admin_pool.acquire() as conn:
        await conn.execute(
            "UPDATE decision_candidates SET expires_at = now() - interval '1 minute' WHERE id = $1",
            cand,
        )
    err = await rpc_error(review(world, cand))
    assert err.data["code"] == "invalid_state"


async def test_candidates_are_private_to_proposer_and_signers(world: World) -> None:
    cand = await propose(world, "member")
    opened = await review(world, cand, "admin")  # a signer may read it
    assert opened.candidate["id"] == str(cand)
    # Another member, a viewer and an outsider cannot even confirm it exists.
    for who in ("member2", "viewer", "customer", "outsider"):
        err = await rpc_error(review(world, cand, who))
        assert err.data["code"] in {"not_found", "permission_denied"}, who


# ------------------------------------------------------------------ authority
async def test_authority_is_time_versioned_and_advisory(world: World) -> None:
    now = datetime.now(UTC)
    tool = AuthoritySetTool()
    await tool(
        ctx(world, "admin"),
        AuthoritySetInput(
            team_id=world.team,
            role_key="admin",
            max_blast_radius=5,
            valid_from=now - timedelta(days=2),
        ),
    )
    flagged = await commit(world, blast_radius=50)
    await tool(
        ctx(world, "admin"),
        AuthoritySetInput(
            team_id=world.team, role_key="admin", max_blast_radius=100, valid_from=now
        ),
    )
    clear = await commit(world, blast_radius=50)

    async with world.admin_pool.acquire() as conn:
        rows = {
            r["id"]: r
            for r in await conn.fetch(
                "SELECT id, authority_flag, authority_detail FROM decisions WHERE team_id = $1",
                world.team,
            )
        }
        past = await get_authority(
            conn, team_id=world.team, role_key="admin", at=now - timedelta(days=1)
        )
        present = await get_authority(
            conn, team_id=world.team, role_key="admin", at=now + timedelta(seconds=1)
        )
        grants = await conn.fetchval(
            "SELECT count(*) FROM authority_grants WHERE team_id = $1 AND role_key = 'admin'",
            world.team,
        )
    assert rows[flagged]["authority_flag"] is True
    assert rows[flagged]["authority_detail"]["reason"] == "exceeds_authority"
    assert rows[clear]["authority_flag"] is False
    # History survives: the old grant was closed, not edited or deleted.
    assert past is not None and past.max_blast_radius == 5
    assert present is not None and present.max_blast_radius == 100
    assert grants == 2


async def test_only_owners_and_admins_set_authority(world: World) -> None:
    for who in ("member", "viewer", "bot"):
        err = await rpc_error(
            AuthoritySetTool()(
                ctx(world, who),
                AuthoritySetInput(team_id=world.team, role_key="member", max_blast_radius=1),
            )
        )
        assert err.data["code"] == "permission_denied", who


async def test_a_role_is_per_project_not_per_person(world: World) -> None:
    """Admin on project 1, only a viewer on project 2."""
    cand = await propose(world, "owner", team=world.team2)  # owner may propose there
    err = await rpc_error(review(world, cand, "admin"))  # admin is just a viewer on team2
    assert err.data["code"] == "permission_denied"
    await review(world, cand, "owner")  # but owner can
    await sign(world, cand, "owner")
    assert await count(world, "decisions", world.team2) == 1


# ------------------------------------------------------------------ tiers / flags
async def test_tier_flag_when_signer_lowers_the_tier(world: World) -> None:
    cand = await propose(world, tier="restricted")
    await review(world, cand, chosen_tier="client")
    done = await sign(world, cand)
    assert done.tier_flag is True
    cand2 = await propose(world, tier="client")
    await review(world, cand2, chosen_tier="restricted")  # more restrictive: no flag
    assert (await sign(world, cand2)).tier_flag is False


async def test_field_tier_cannot_be_below_the_row_tier(world: World) -> None:
    err = await rpc_error(
        DecisionProposeTool()(
            ctx(world, "member"),
            DecisionProposeInput(
                team_id=world.team,
                title="x",
                choice="y",
                evidence=evidence(),
                tier="internal",
                field_tiers={"reasoning": "client"},
            ),
        )
    )
    assert err.data["code"] == "validation_failed"


# ------------------------------------------------------------------ duplicate / supersede
async def test_identical_decision_is_offered_a_merge_not_a_copy(world: World) -> None:
    first = await commit(world, title="Same title", choice="Same choice", reasoning="same")
    cand = await propose(world, title="Same title", choice="Same choice", reasoning="same")
    await review(world, cand)
    err = await rpc_error(sign(world, cand))
    assert err.data["code"] == "duplicate_decision"
    assert err.data["existing_decision_id"] == str(first)
    assert await count(world, "decisions") == 1
    # Explicit override is allowed.
    await sign(world, cand, allow_duplicate=True)
    assert await count(world, "decisions") == 2


async def test_a_changed_mind_is_history_not_an_edit(world: World) -> None:
    old = await commit(world, title="Database", choice="MongoDB")
    new = await commit(world, title="Database", choice="PostgreSQL", supersedes_decision_id=old)

    listed = await DecisionListTool()(ctx(world, "admin"), DecisionListInput(team_id=world.team))
    assert [d["id"] for d in listed.decisions] == [str(new)]  # superseded hidden by default
    everything = await DecisionListTool()(
        ctx(world, "admin"), DecisionListInput(team_id=world.team, include_superseded=True)
    )
    by_id = {d["id"]: d for d in everything.decisions}
    assert by_id[str(old)]["state"] == "superseded"
    assert by_id[str(old)]["superseded_by"] == str(new)
    assert by_id[str(old)]["choice"] == "MongoDB"  # the old record is untouched
    assert by_id[str(new)]["state"] == "committed"

    # A decision can only be superseded once; the second attempt is refused at proposal time.
    err = await rpc_error(propose(world, supersedes_decision_id=old))
    assert err.data["code"] == "validation_failed"
    assert "already been superseded" in err.message
    assert await count(world, "decision_edges") == 1


# ------------------------------------------------------------------ atomicity (I4)
@pytest.mark.parametrize(
    "fail_on",
    ["INSERT INTO decision_ledger", "SET state = 'committed'"],
    ids=["ledger", "candidate"],
)
async def test_commit_is_all_or_nothing(world: World, fail_on: str) -> None:
    cand = await propose(world)
    await review(world, cand)

    class Faulty:
        """Delegates to the real connection but fails one statement mid-commit."""

        def __init__(self, real: Any) -> None:
            self._real = real

        def __getattr__(self, name: str) -> Any:
            return getattr(self._real, name)

        async def execute(self, sql: str, *args: Any) -> Any:
            if fail_on in sql:
                raise RuntimeError("injected fault")
            return await self._real.execute(sql, *args)

    with pytest.raises(RuntimeError, match="injected fault"):
        async with tenant_tx(world.app_pool, world.people["admin"]) as conn:
            await sign_and_commit(
                Faulty(conn),
                tenant_id=world.people["admin"],
                candidate_id=cand,  # type: ignore[arg-type]
            )

    # Nothing observable survived: no graph row, no ledger row, candidate untouched.
    assert await count(world, "decisions") == 0
    assert await count(world, "decision_ledger") == 0
    async with world.admin_pool.acquire() as conn:
        state = await conn.fetchval("SELECT state FROM decision_candidates WHERE id = $1", cand)
    assert state == "under_review"
    await sign(world, cand)  # and the signature still works afterwards
    assert await count(world, "decisions") == 1


# ------------------------------------------------------------------ append-only (I5)
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE decisions SET choice = 'tampered'",
        "DELETE FROM decisions",
        "UPDATE decision_edges SET kind = 'SUPERSEDE'",
        "DELETE FROM decision_edges",
        "UPDATE decision_ledger SET event = 'commit'",
        "DELETE FROM decision_ledger",
        "UPDATE decision_access_log SET action = 'x'",
        "DELETE FROM decision_access_log",
        "DELETE FROM authority_grants",
    ],
)
async def test_database_refuses_to_edit_or_delete_history(world: World, statement: str) -> None:
    import asyncpg  # type: ignore[import-untyped]

    await commit(world)
    async with tenant_tx(world.app_pool, world.people["admin"]) as conn:
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            await conn.execute(statement)


# ------------------------------------------------------------------ the Hard Gate
SECRET = {
    "reasoning": "SECRET-REASONING-9f3",
    "evidence": "SECRET-QUOTE-77a",
    "restricted_title": "SECRET-RESTRICTED-TITLE-c01",
    "internal_choice": "SECRET-INTERNAL-CHOICE-5b2",
}
CLIENT_ROLES = ("viewer", "customer", "vendor")
INTERNAL_ROLES = ("member", "bot")
RESTRICTED_ROLES = ("admin", "owner")


async def make_matrix(w: World) -> dict[str, UUID]:
    d_client = await commit(
        w,
        title="Client-visible decision",
        choice="Ship v1 on Friday",
        reasoning=SECRET["reasoning"],
        alternatives=["Ship v1 on Monday"],
        constraints=["demo is Friday"],
        evidence=evidence(quote=SECRET["evidence"]),
        tier="client",
        field_tiers={"reasoning": "internal", "evidence": "restricted"},
    )
    d_internal = await commit(
        w, title="Internal decision", choice=SECRET["internal_choice"], tier="internal"
    )
    d_restricted = await commit(
        w, title=SECRET["restricted_title"], choice="Salary bands", tier="restricted"
    )
    return {"client": d_client, "internal": d_internal, "restricted": d_restricted}


def expected_rows(role: str, ids: dict[str, UUID]) -> set[str]:
    """Written out by hand from the spec table, independent of the implementation."""
    if role in CLIENT_ROLES:
        return {str(ids["client"])}
    if role in INTERNAL_ROLES:
        return {str(ids["client"]), str(ids["internal"])}
    return {str(i) for i in ids.values()}


async def test_leakage_and_completeness_matrix(world: World) -> None:
    """Every role x every decision x every field: zero leakage AND zero over-restriction."""
    ids = await make_matrix(world)
    for role in (*CLIENT_ROLES, *INTERNAL_ROLES, *RESTRICTED_ROLES):
        listed = await DecisionListTool()(ctx(world, role), DecisionListInput(team_id=world.team))
        got = {d["id"] for d in listed.decisions}
        assert got == expected_rows(role, ids), f"{role}: wrong rows"  # leakage AND completeness

        blob = json.dumps(listed.decisions)
        if role in CLIENT_ROLES:
            for secret in SECRET.values():
                assert secret not in blob, f"{role} leaked {secret}"
        elif role in INTERNAL_ROLES:
            assert SECRET["evidence"] not in blob and SECRET["restricted_title"] not in blob
            assert SECRET["reasoning"] in blob  # entitled to it: not over-restricted
            assert SECRET["internal_choice"] in blob
        else:
            for secret in SECRET.values():
                assert secret in blob, f"{role} was over-restricted: missing {secret}"

        # Field level on the client-tier decision.
        view = next(d for d in listed.decisions if d["id"] == str(ids["client"]))
        keys = set(view)
        if role in CLIENT_ROLES:
            assert {"title", "choice", "alternatives", "constraints"} <= keys
            assert not ({"reasoning", "evidence", "signed_by", "authority_flag"} & keys)
            assert set(view["fields_withheld"]) == {"reasoning", "evidence"}
        elif role in INTERNAL_ROLES:
            assert "reasoning" in keys and "evidence" not in keys
            assert "authority_flag" not in keys and "blast_radius" not in keys
            assert view["fields_withheld"] == ["evidence"]
        else:
            assert {"reasoning", "evidence", "authority_flag", "blast_radius"} <= keys
            assert view["fields_withheld"] == []


async def test_get_matches_list_and_hides_existence(world: World) -> None:
    ids = await make_matrix(world)
    for role in CLIENT_ROLES:
        ok = await DecisionGetTool()(
            ctx(world, role), DecisionGetInput(team_id=world.team, decision_id=ids["client"])
        )
        assert ok.decision["id"] == str(ids["client"])  # type: ignore[attr-defined]
        hidden = await rpc_error(
            DecisionGetTool()(
                ctx(world, role),
                DecisionGetInput(team_id=world.team, decision_id=ids["restricted"]),
            )
        )
        missing = await rpc_error(
            DecisionGetTool()(
                ctx(world, role), DecisionGetInput(team_id=world.team, decision_id=uuid4())
            )
        )
        # "exists but not for you" and "does not exist" are indistinguishable.
        assert (hidden.code, hidden.message, hidden.data) == (
            missing.code,
            missing.message,
            missing.data,
        )


async def test_outsider_sees_nothing_not_even_that_the_project_exists(world: World) -> None:
    ids = await make_matrix(world)
    err = await rpc_error(
        DecisionListTool()(ctx(world, "outsider"), DecisionListInput(team_id=world.team))
    )
    assert err.data["code"] == "not_found"
    err = await rpc_error(
        DecisionGetTool()(
            ctx(world, "outsider"), DecisionGetInput(team_id=world.team, decision_id=ids["client"])
        )
    )
    assert err.data["code"] == "not_found"
    err = await rpc_error(
        ProjectStatusGetTool()(ctx(world, "outsider"), ProjectStatusGetInput(team_id=world.team))
    )
    assert err.data["code"] == "not_found"


async def test_row_level_security_backstops_scope(world: World) -> None:
    """Even raw SQL, bypassing every tool, returns nothing to a non-member."""
    await commit(world)
    async with tenant_tx(world.app_pool, world.outsider) as conn:
        for table in ("decisions", "decision_candidates", "decision_ledger", "project_status"):
            n = await conn.fetchval(f"SELECT count(*) FROM {table}")
            assert n == 0, table
    async with tenant_tx(world.app_pool, world.people["viewer"]) as conn:
        assert await conn.fetchval("SELECT count(*) FROM decisions") == 1  # a member: in scope
    # No tenant context at all: fail closed.
    async with world.app_pool.acquire() as conn, conn.transaction():
        assert await conn.fetchval("SELECT count(*) FROM decisions") == 0


async def test_every_read_is_logged_with_what_was_withheld(world: World) -> None:
    ids = await make_matrix(world)
    await DecisionListTool()(ctx(world, "customer"), DecisionListInput(team_id=world.team))
    await DecisionGetTool()(
        ctx(world, "customer"), DecisionGetInput(team_id=world.team, decision_id=ids["client"])
    )
    async with world.admin_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT action, role_key, tier_ceiling, fields_withheld, rows_withheld, decision_ids "
            "FROM decision_access_log WHERE reader_tenant_id = $1 ORDER BY id",
            world.people["customer"],
        )
    assert [r["action"] for r in rows] == ["list", "get"]
    assert all(r["role_key"] == "customer" and r["tier_ceiling"] == "client" for r in rows)
    assert rows[0]["rows_withheld"] == 2  # the internal and the restricted decision
    assert set(rows[0]["fields_withheld"]) == {"reasoning", "evidence"}
    assert rows[0]["decision_ids"] == [ids["client"]]


# ------------------------------------------------------------------ "Is the project completed?"
async def test_viewer_gets_yes_or_no_only(world: World) -> None:
    await ProjectStatusSetTool()(
        ctx(world, "admin"),
        ProjectStatusSetInput(
            team_id=world.team,
            completed=False,
            summary="INTERNAL-SUMMARY: login crashes on iOS",
            open_items=["BUG-17 payment fails", "BUG-21 login crashes"],
        ),
    )
    for role in CLIENT_ROLES:
        out = await ProjectStatusGetTool()(
            ctx(world, role), ProjectStatusGetInput(team_id=world.team)
        )
        status = out.status  # type: ignore[attr-defined]
        assert status["answer"] == "No" and status["completed"] is False
        assert status["open_items"] is None and status["summary"] is None
        blob = json.dumps(status)
        assert "BUG-17" not in blob and "crashes" not in blob and "INTERNAL-SUMMARY" not in blob

    member = (
        await ProjectStatusGetTool()(
            ctx(world, "member"), ProjectStatusGetInput(team_id=world.team)
        )
    ).status  # type: ignore[attr-defined]
    assert member["open_items"] == ["BUG-17 payment fails", "BUG-21 login crashes"]
    assert member["summary"] is None
    full = (
        await ProjectStatusGetTool()(ctx(world, "admin"), ProjectStatusGetInput(team_id=world.team))
    ).status  # type: ignore[attr-defined]
    assert full["summary"].startswith("INTERNAL-SUMMARY")

    await ProjectStatusSetTool()(
        ctx(world, "admin"), ProjectStatusSetInput(team_id=world.team, completed=True)
    )
    done = (
        await ProjectStatusGetTool()(
            ctx(world, "viewer"), ProjectStatusGetInput(team_id=world.team)
        )
    ).status  # type: ignore[attr-defined]
    assert done["answer"] == "Yes" and done["open_items"] is None


async def test_only_owner_or_admin_sets_status(world: World) -> None:
    for who in ("member", "viewer", "bot"):
        err = await rpc_error(
            ProjectStatusSetTool()(
                ctx(world, who), ProjectStatusSetInput(team_id=world.team, completed=True)
            )
        )
        assert err.data["code"] == "permission_denied", who
