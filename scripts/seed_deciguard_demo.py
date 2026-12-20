#!/usr/bin/env python3
"""Seed a demo project: a decision graph you can actually look at.

Creates one project with five people in five different roles, a handful of
decisions with real alternatives and constraints, edges between them, and a
retained transcript behind every evidence span — so the whole path runs, from
"somebody said something in a chat" to "a client-facing viewer sees a filtered
graph".

Then it prints the same graph as each role sees it, side by side. That table
is the demonstration: the rows and columns a role is missing are not hidden by
the screen, they were removed before the data left the database.

    MEM_MCP_TEST_DSN=postgresql://... python scripts/seed_deciguard_demo.py

Pass --keep to leave the data in place (the web UI needs it to show anything);
the default is to clean up after printing, so the script is safe to re-run.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg  # type: ignore[import-untyped]

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from mem_mcp.capture.evidence import turn_hash
from mem_mcp.capture.transcript import TurnIn, ingest
from mem_mcp.db.pool import _init_connection
from mem_mcp.db.tenant_tx import tenant_tx
from mem_mcp.decisions import (
    open_review,
    propose_candidate,
    set_authority_grant,
    sign_and_commit,
)
from mem_mcp.gate import read_graph
from mem_mcp.teams.assignments import assign_role

ROLES = {
    "Priya (owner)": "owner",
    "Arjun (admin)": "admin",
    "Meera (member)": "member",
    "Dev (viewer)": "viewer",
    "Northwind Ltd (customer)": "customer",
}

CONVO = "demo-chat-2026-12"

# The conversation the decisions are extracted from. Every quote below really
# is a substring of one of these turns -- the server checks, so it has to be.
TURNS: list[tuple[int, str, str]] = [
    (
        0,
        "user",
        "Before we pick anything: the client has told us twice that nothing can "
        "leave their own infrastructure. That's non-negotiable.",
    ),
    (
        1,
        "assistant",
        "Understood. That rules out managed services. For vector search the "
        "realistic options are then Postgres with pgvector, a self-hosted "
        "Weaviate, or Qdrant.",
    ),
    (
        2,
        "user",
        "Pinecone's per-month cost is more than the whole project budget anyway, "
        "so it was never really on the table. Let's go with Postgres and pgvector "
        "- we already run Postgres for everything else and one database is one "
        "thing to operate.",
    ),
    (
        3,
        "user",
        "For auth, Keycloak is the obvious self-hosted choice. Cognito would be "
        "simpler but it's AWS-hosted, so the same constraint kills it.",
    ),
    (
        4,
        "assistant",
        "Noted. That makes the auth decision depend on the self-hosting "
        "commitment rather than being an independent choice.",
    ),
    (
        5,
        "user",
        "One more: we are not shipping the admin console in v1. Northwind's "
        "renewal is in March and we'd rather land the core on time than land "
        "everything late. That's a scope cut, not a cancellation.",
    ),
]

SELF_HOST = "Client requires everything on their own infrastructure"
BUDGET = "Fixed project budget"


def span(quote: str, index: int) -> dict[str, Any]:
    text = next(t for i, _, t in TURNS if i == index)
    assert quote in text, f"demo bug: {quote!r} is not in turn {index}"
    return {
        "quote": quote,
        "conversation_id": CONVO,
        "turn_index": index,
        "turn_hash": turn_hash(text),
    }


async def commit_one(pool: Any, proposer: UUID, signer: UUID, team: UUID, **fields: Any) -> UUID:
    """propose -> review -> sign, the full governed path."""
    async with tenant_tx(pool, proposer) as conn:
        made = await propose_candidate(
            conn,
            tenant_id=proposer,
            team_id=team,
            reasoning=fields.pop("reasoning", ""),
            alternatives=fields.pop("alternatives", []),
            constraints=fields.pop("constraints", []),
            field_tiers=fields.pop("field_tiers", {}),
            blast_radius=fields.pop("blast_radius", 0),
            supersedes_decision_id=fields.pop("supersedes_decision_id", None),
            links=fields.pop("links", []),
            **fields,
        )
    async with tenant_tx(pool, signer) as conn:
        await open_review(conn, tenant_id=signer, candidate_id=made["id"])
    async with tenant_tx(pool, signer) as conn:
        done = await sign_and_commit(conn, tenant_id=signer, candidate_id=made["id"])
    return done["decision_id"]  # type: ignore[no-any-return]


async def build(pool: Any) -> tuple[UUID, dict[str, UUID]]:
    people: dict[str, UUID] = {}
    async with pool.acquire() as conn, conn.transaction():
        for label in ROLES:
            people[label] = await conn.fetchval(
                "INSERT INTO tenants (email) VALUES ($1) RETURNING id",
                f"demo-{uuid4()}@example.test",
            )
        team = await conn.fetchval(
            "INSERT INTO teams (name, created_by_tenant_id) VALUES ($1, $2) RETURNING id",
            f"DeciGuard demo {uuid4().hex[:6]}",
            people["Priya (owner)"],
        )
        for label, role in ROLES.items():
            await assign_role(
                conn,
                parent_team_id=team,
                member_kind="user",
                member_id=people[label],
                role_key=role,
                assigned_by_user_id=people["Priya (owner)"],
            )

    author = people["Meera (member)"]
    signer = people["Arjun (admin)"]

    # Give the admin a real authority ceiling. With no grant at all every
    # signature is flagged, which makes the flag mean "a signature happened"
    # rather than "this one went past what the signer was entrusted with" --
    # and a warning that fires on everything is a warning nobody reads. At
    # 500, three of the four decisions sign clean and the scope cut (blast
    # radius 600) is the one that stands out, which is the point of the flag.
    async with tenant_tx(pool, people["Priya (owner)"]) as conn:
        await set_authority_grant(
            conn,
            tenant_id=people["Priya (owner)"],
            team_id=team,
            role_key="admin",
            max_blast_radius=500,
            valid_from=datetime.now(UTC) - timedelta(days=1),
        )

    # Step 1: retain the conversation. Nothing can be proposed before this.
    async with tenant_tx(pool, author) as conn:
        await ingest(
            conn,
            tenant_id=author,
            team_id=team,
            conversation_id=CONVO,
            turns=[TurnIn(turn_index=i, speaker=s, text=t) for i, s, t in TURNS],  # type: ignore[arg-type]
        )

    # Step 2: the decisions, in dependency order.
    hosting = await commit_one(
        pool,
        author,
        signer,
        team,
        title="Self-host everything on the client's infrastructure",
        choice="All services run inside Northwind's own data centre; no managed cloud services",
        reasoning=(
            "The client has stated twice that nothing may leave their infrastructure. "
            "Every other decision inherits this."
        ),
        alternatives=[
            "AWS managed services",
            "A hybrid split with non-sensitive workloads in the cloud",
        ],
        constraints=[SELF_HOST],
        tier="client",
        blast_radius=400,
        evidence=[span("nothing can leave their own infrastructure", 0)],
    )

    database = await commit_one(
        pool,
        author,
        signer,
        team,
        title="Use PostgreSQL with pgvector for vector search",
        choice="PostgreSQL 16 with the pgvector extension, self-hosted",
        reasoning=(
            "Managed options are excluded by the self-hosting commitment, and Pinecone's "
            "cost exceeds the project budget regardless. Postgres is already operated for "
            "everything else, so this adds no new thing to run."
        ),
        alternatives=["Pinecone", "Self-hosted Weaviate", "Qdrant"],
        constraints=[SELF_HOST, BUDGET],
        tier="client",
        blast_radius=120,
        evidence=[
            span("Let's go with Postgres and pgvector", 2),
            span("Pinecone's per-month cost is more than the whole project budget", 2),
            span("Postgres with pgvector, a self-hosted", 1),
        ],
        links=[{"kind": "DEPENDS_ON", "decision_id": str(hosting)}],
    )

    await commit_one(
        pool,
        author,
        signer,
        team,
        title="Use Keycloak for authentication",
        choice="Keycloak, self-hosted alongside the application",
        reasoning=(
            "Cognito is simpler to operate but is AWS-hosted, which the self-hosting "
            "commitment rules out. This is a consequence of that decision, not an "
            "independent choice."
        ),
        alternatives=["AWS Cognito", "Auth0", "Roll our own session auth"],
        constraints=[SELF_HOST],
        tier="client",
        blast_radius=90,
        evidence=[span("Keycloak is the obvious self-hosted choice", 3)],
        links=[{"kind": "DEPENDS_ON", "decision_id": str(hosting)}],
    )

    # Somebody — a person, or an agent following the old mem-capture skill —
    # wrote the scope cut down as a plain memory first. It is team-visible,
    # and `team_members` is what memory RLS reads, so every role in the
    # project can read it. This is the state the exposure flag exists to
    # report, and it is the normal state: the memory almost always comes first.
    loose_note = None
    async with pool.acquire() as conn:
        loose_note = await conn.fetchval(
            """
            INSERT INTO memories
                (tenant_id, team_id, content, content_hash, source_kind, type, visibility)
            VALUES ($1, $2, $3, md5($3), 'claude_chat', 'note', 'team')
            RETURNING id
            """,
            author,
            team,
            "Dropping the admin console from v1 - Northwind renewal is in March.",
        )

    # The one a client must not see: it names their renewal date and a scope cut.
    await commit_one(
        pool,
        author,
        signer,
        team,
        title="Cut the admin console from v1",
        choice="The admin console ships in v1.1; v1 covers capture, review and the graph",
        reasoning=(
            "Northwind's renewal is in March and the core is worth more on time than the "
            "whole scope late."
        ),
        alternatives=["Ship everything in v1 and move the date", "Ship a read-only console"],
        constraints=["Northwind renewal in March", BUDGET],
        tier="restricted",
        blast_radius=600,
        evidence=[span("we are not shipping the admin console in v1", 5)],
        links=[{"kind": "INFORMED_BY", "decision_id": str(database)}],
        # Declaring the loose memory is what lets the signer see, before they
        # choose a tier, that an ungoverned copy already exists.
        memory_ids=[{"kind": "records", "memory_id": str(loose_note)}],
    )

    return team, people


async def show(pool: Any, team: UUID, people: dict[str, UUID]) -> None:
    print(f"\n{'ROLE':<26} {'DECISIONS':>9} {'EDGES':>6} {'CONSTR':>7}   WITHHELD")
    print("-" * 86)
    for label, tenant in people.items():
        async with tenant_tx(pool, tenant) as conn:
            g = await read_graph(conn, tenant_id=tenant, team_id=team)
        if g is None:
            print(f"{label:<26} {'—':>9} {'—':>6} {'—':>7}   project not visible")
            continue
        w = g["withheld"]
        bits = []
        if w["rows"]:
            bits.append(f"{w['rows']} decision(s)")
        if w["edges"]:
            bits.append(f"{w['edges']} edge(s)")
        if w["fields"]:
            bits.append(f"fields: {', '.join(w['fields'])}")
        print(
            f"{label:<26} {len(g['nodes']):>9} {len(g['edges']):>6} "
            f"{len(g['constraints']):>7}   {'; '.join(bits) or 'nothing'}"
        )

    async with pool.acquire() as conn:
        flagged = await conn.fetch(
            """
            SELECT d.title, d.tier, d.exposure_flag, d.exposure_detail
            FROM decisions d WHERE d.team_id = $1 AND d.exposure_flag
            """,
            team,
        )
    if flagged:
        print("\nExposure flags raised at signing:")
        for row in flagged:
            n = len(row["exposure_detail"].get("memories", []))
            print(
                f"  {row['title'][:46]:<46} tier={row['tier']:<10} "
                f"{n} team-visible memory/memories state it"
            )
        print(
            "  ^ the decision is governed; the memory is not. Signing was not blocked -\n"
            "    the memory already existed, so refusing would have removed the governed\n"
            "    record and left the loose one standing."
        )

    # The leak test, stated as a fact rather than a hope.
    secret = "Northwind renewal in March"
    for label in ("Dev (viewer)", "Northwind Ltd (customer)"):
        tenant = people[label]
        async with tenant_tx(pool, tenant) as conn:
            g = await read_graph(conn, tenant_id=tenant, team_id=team)
        blob = repr(g)
        assert secret not in blob, f"LEAK: {label} can see {secret!r}"
        assert "admin console" not in blob.lower(), f"LEAK: {label} can see the scope cut"
    print(
        f"\nChecked: neither the viewer nor the customer payload contains {secret!r}\n"
        "or any trace of the restricted decision — not as a node, an edge, or a constraint."
    )


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--keep", action="store_true", help="leave the demo data in the database")
    args = ap.parse_args()

    dsn = os.environ.get("MEM_MCP_TEST_DSN")
    if not dsn:
        raise SystemExit("set MEM_MCP_TEST_DSN first")

    # _init_connection registers the project's jsonb codecs. Without it every
    # list-valued column (alternatives, constraints, evidence, links) is handed
    # to the driver as a Python list where it expects a string.
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_init_connection)
    assert pool is not None
    try:
        team, people = await build(pool)
        await show(pool, team, people)
        if args.keep:
            print(f"\nKept. Open the UI at /decisions?team_id={team}")
        else:
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM teams WHERE id = $1", team)
                await conn.execute("DELETE FROM tenants WHERE id = ANY($1)", list(people.values()))
            print("\nCleaned up. Re-run with --keep to browse it in the web UI.")
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
