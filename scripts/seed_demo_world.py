#!/usr/bin/env python3
"""Build a project worth looking at: five roles, real decisions, one real leak.

Run once after the stack is up. Everything here goes through the production
code path — `conversation_ingest`, `propose_candidate`, `open_review`,
`sign_and_commit` — so the demo is the system working, not fixtures written
straight into tables. If the governance layer were broken, this script would
fail rather than produce a convincing-looking database.

The one exception is `memories`, inserted directly: the point of those rows is
the *state* they create (an ungoverned copy of a governed decision), and going
through `memory.write` would drag in embeddings and chunking that have nothing
to do with what is being shown.

    python scripts/seed_demo_world.py            # build it
    python scripts/seed_demo_world.py --reset    # wipe the demo project first
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg  # type: ignore[import-untyped]

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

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
from mem_mcp.teams.assignments import assign_role
from mem_mcp.work import add_comment, create_work_item

PROJECT = "Northwind Platform"
CONVO = "demo-chat-2026-12"

# email -> (display, role in the catalog, legacy team_members role or None)
#
# `team_members` is what the MEMORY store's RLS reads and its CHECK allows only
# admin/member/viewer; `team_role_assignments` is what the DECISION store reads
# and knows seven roles. Production keeps both populated. Seeding both is what
# makes the memory-exposure demo honest — see docs for why the two disagreeing
# is itself a finding.
PEOPLE: dict[str, tuple[str, str, str | None]] = {
    "priya@northwind.test": ("Priya Nair", "owner", "admin"),
    "arjun@northwind.test": ("Arjun Rao", "admin", "admin"),
    "meera@northwind.test": ("Meera Shah", "member", "member"),
    "capture-bot@northwind.test": ("Capture Agent", "service-bot", None),
    "dev@northwind.test": ("Dev Kapoor", "viewer", "viewer"),
    "vendor@acme.test": ("Acme Consulting", "vendor", None),
    "ops@northwind.test": ("Northwind Ops", "customer", None),
}

TURNS: list[tuple[int, str, str]] = [
    (
        0,
        "user",
        "Before we pick anything: the client has told us twice that nothing can leave "
        "their own infrastructure. That's non-negotiable.",
    ),
    (
        1,
        "assistant",
        "Understood. That rules out managed services. For vector search the realistic "
        "options are then Postgres with pgvector, a self-hosted Weaviate, or Qdrant.",
    ),
    (
        2,
        "user",
        "Pinecone's per-month cost is more than the whole project budget anyway, so it "
        "was never really on the table. Let's go with Postgres and pgvector - we already "
        "run Postgres for everything else and one database is one thing to operate.",
    ),
    (
        3,
        "user",
        "For auth, Keycloak is the obvious self-hosted choice. Cognito would be simpler "
        "but it's AWS-hosted, so the same constraint kills it.",
    ),
    (
        4,
        "assistant",
        "Noted. That makes the auth decision depend on the self-hosting commitment "
        "rather than being an independent choice.",
    ),
    (
        5,
        "user",
        "One more: we are not shipping the admin console in v1. Northwind's renewal is "
        "in March and we'd rather land the core on time than land everything late. "
        "That's a scope cut, not a cancellation.",
    ),
    (
        6,
        "user",
        "Actually, revisit the vector store. pgvector's recall at our corpus size is "
        "fine, but we should move the embeddings to a separate read replica so search "
        "load doesn't sit on the write path.",
    ),
]

SELF_HOST = "Client requires everything on their own infrastructure"
BUDGET = "Fixed project budget"


def span(quote: str, index: int) -> dict[str, Any]:
    """An evidence span over a real turn. Asserts the quote is genuinely in it."""
    text = next(t for i, _, t in TURNS if i == index)
    assert quote in text, f"seed bug: {quote!r} is not verbatim in turn {index}"
    return {
        "quote": quote,
        "conversation_id": CONVO,
        "turn_index": index,
        "turn_hash": turn_hash(text),
    }


async def commit(pool: Any, proposer: UUID, signer: UUID, team: UUID, **fields: Any) -> UUID:
    """propose -> review -> sign. The whole governed path, every time."""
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
            memory_ids=fields.pop("memory_ids", []),
            **fields,
        )
    tier = fields.get("tier", "internal")
    async with tenant_tx(pool, signer) as conn:
        await open_review(conn, tenant_id=signer, candidate_id=made["id"], chosen_tier=tier)
    async with tenant_tx(pool, signer) as conn:
        done = await sign_and_commit(conn, tenant_id=signer, candidate_id=made["id"])
    return done["decision_id"]  # type: ignore[no-any-return]


async def reset(pool: Any) -> None:
    """Remove the previous demo project so the seed can be re-run.

    Almost every table that points at ``tenants`` cascades, so deleting the
    people is usually enough. ``audit_log`` is the exception: its
    ``actor_identity_id`` references ``tenant_identities`` with NO ACTION,
    deliberately — an audit trail that disappears when you delete the person
    it is about is not an audit trail. Correct for production, and fatal here,
    because the first thing anyone does after seeding is sign in, which writes
    an audit row.

    The effect is a seed that works perfectly on a fresh database and fails
    the second time *only for people who actually used the app* — the one
    group guaranteed to hit it. Clearing the demo tenants' own audit rows
    first is the fix; nothing else's history is touched.
    """
    async with pool.acquire() as conn:
        teams = await conn.fetch("SELECT id FROM teams WHERE name = $1", PROJECT)
        for t in teams:
            await conn.execute("DELETE FROM teams WHERE id = $1", t["id"])
        cleared = await conn.execute(
            """
            DELETE FROM audit_log
            WHERE actor_identity_id IN (
                SELECT ti.id
                FROM tenant_identities ti
                JOIN tenants t ON t.id = ti.tenant_id
                WHERE t.email = ANY($1::text[])
            )
            """,
            list(PEOPLE),
        )
        await conn.execute("DELETE FROM tenants WHERE email = ANY($1::text[])", list(PEOPLE))
    print(f"  reset: previous demo project removed ({cleared.split()[-1]} audit rows)")


async def build(pool: Any) -> tuple[UUID, dict[str, UUID]]:
    people: dict[str, UUID] = {}
    async with pool.acquire() as conn, conn.transaction():
        for email, (display, _role, _legacy) in PEOPLE.items():
            tenant = await conn.fetchval(
                "INSERT INTO tenants (email, display_name) VALUES ($1, $2) RETURNING id",
                email,
                display,
            )
            # A linked identity so the session row carries real provenance,
            # exactly as the Cognito callback would create it.
            await conn.execute(
                """
                INSERT INTO tenant_identities
                    (tenant_id, cognito_sub, cognito_username, provider, email, is_primary)
                VALUES ($1, $2, $3, 'cognito', $4, true)
                """,
                tenant,
                f"demo-{uuid4()}",
                display,
                email,
            )
            people[email] = tenant

        owner = people["priya@northwind.test"]
        team = await conn.fetchval(
            "INSERT INTO teams (name, created_by_tenant_id) VALUES ($1, $2) RETURNING id",
            PROJECT,
            owner,
        )
        for email, (_d, role, legacy) in PEOPLE.items():
            await assign_role(
                conn,
                parent_team_id=team,
                member_kind="user",
                member_id=people[email],
                role_key=role,
                assigned_by_user_id=owner,
            )
            if legacy:
                await conn.execute(
                    """
                    INSERT INTO team_members (team_id, tenant_id, role, status, added_by_tenant_id)
                    VALUES ($1, $2, $3, 'active', $4) ON CONFLICT DO NOTHING
                    """,
                    team,
                    people[email],
                    legacy,
                    owner,
                )

    author = people["meera@northwind.test"]
    bot = people["capture-bot@northwind.test"]
    signer = people["arjun@northwind.test"]
    owner = people["priya@northwind.test"]

    # An authority ceiling, so the authority flag means something. Without a
    # grant every signature is flagged, and a warning that fires on everything
    # is a warning nobody reads.
    async with tenant_tx(pool, owner) as conn:
        await set_authority_grant(
            conn,
            tenant_id=owner,
            team_id=team,
            role_key="admin",
            max_blast_radius=500,
            valid_from=datetime.now(UTC) - timedelta(days=1),
        )

    # Retain the conversation. Nothing can be proposed before this exists.
    async with tenant_tx(pool, author) as conn:
        await ingest(
            conn,
            tenant_id=author,
            team_id=team,
            conversation_id=CONVO,
            turns=[TurnIn(turn_index=i, speaker=s, text=t) for i, s, t in TURNS],  # type: ignore[arg-type]
        )

    hosting = await commit(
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
        alternatives=["AWS managed services", "Hybrid: non-sensitive workloads in the cloud"],
        constraints=[SELF_HOST],
        tier="client",
        blast_radius=400,
        evidence=[span("nothing can leave their own infrastructure", 0)],
    )

    database = await commit(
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

    # Proposed by the agent, signed by a human — the service-bot may never sign.
    auth = await commit(
        pool,
        bot,
        signer,
        team,
        title="Use Keycloak for authentication",
        choice="Keycloak, self-hosted alongside the application",
        reasoning=(
            "Cognito is simpler to operate but is AWS-hosted, which the self-hosting "
            "commitment rules out. A consequence of that decision, not an independent choice."
        ),
        alternatives=["AWS Cognito", "Auth0", "Roll our own session auth"],
        constraints=[SELF_HOST],
        tier="client",
        blast_radius=90,
        evidence=[span("Keycloak is the obvious self-hosted choice", 3)],
        links=[{"kind": "DEPENDS_ON", "decision_id": str(hosting)}],
    )

    # The ungoverned copy, written before anyone thought to govern it. This is
    # the normal order of events, which is what makes it worth showing.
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
        await conn.execute(
            """
            INSERT INTO memories
                (tenant_id, team_id, content, content_hash, source_kind, type, visibility)
            VALUES ($1, $2, $3, md5($3), 'claude_chat', 'fact', 'team')
            """,
            author,
            team,
            "Northwind runs Postgres 16 in their own Mumbai data centre.",
        )

    console = await commit(
        pool,
        author,
        signer,
        team,
        title="Cut the admin console from v1",
        choice="The admin console ships in v1.1; v1 covers capture, review and the graph",
        reasoning=(
            "Northwind's renewal is in March and the core is worth more on time than "
            "the whole scope late."
        ),
        alternatives=["Ship everything in v1 and move the date", "Ship a read-only console"],
        constraints=["Northwind renewal in March", BUDGET],
        tier="restricted",
        blast_radius=600,
        evidence=[span("we are not shipping the admin console in v1", 5)],
        links=[{"kind": "INFORMED_BY", "decision_id": str(database)}],
        memory_ids=[{"kind": "records", "memory_id": str(loose_note)}],
    )

    # A reversal, so the supersede edge and the "history, not an edit" rule are
    # both visible on screen.
    replica = await commit(
        pool,
        author,
        signer,
        team,
        title="Move embeddings to a read replica",
        choice="pgvector stays, but embedding search runs against a dedicated read replica",
        reasoning=(
            "Recall at our corpus size is fine; the concern is search load sitting on "
            "the write path. A replica solves that without changing the store."
        ),
        alternatives=["Move to a dedicated vector database", "Accept the load on the primary"],
        constraints=[SELF_HOST],
        tier="internal",
        blast_radius=80,
        evidence=[span("move the embeddings to a separate read replica", 6)],
        supersedes_decision_id=database,
    )

    # One draft left unsigned, so the review queue is not empty on first look.
    async with tenant_tx(pool, bot) as conn:
        await propose_candidate(
            conn,
            tenant_id=bot,
            team_id=team,
            title="Adopt Caddy as the reverse proxy",
            choice="Caddy, for automatic TLS and a smaller config surface than nginx",
            reasoning="Automatic certificate management removes a recurring manual step.",
            alternatives=["nginx", "Traefik", "HAProxy"],
            constraints=[SELF_HOST],
            evidence=[span("nothing can leave their own infrastructure", 0)],
            tier="internal",
            field_tiers={},
            blast_radius=40,
            supersedes_decision_id=None,
            links=[],
            memory_ids=[],
        )

    await add_work_and_discussion(
        pool,
        team,
        people,
        {
            "hosting": hosting,
            "database": database,
            "auth": auth,
            "console": console,
            "replica": replica,
        },
    )

    return team, people


# --------------------------------------------------------------------- work
#
# Effort is Fibonacci-ish and deliberately uneven. A board where every task
# is worth 1 produces a progress bar that moves fastest when the least is
# happening, which is the specific failure the `effort` column exists to
# avoid — so the seed has to show it being uneven or the column looks like
# decoration.
#
# Two of these hang off the restricted "Cut the admin console" decision.
# Those are the interesting rows: they are what a client would otherwise
# learn the decision from. "Remove admin console nav entry", assigned and
# 60% done, tells you everything the restricted decision says. Invariant
# I13 removes them for client-tier roles, and the demo is worth nothing
# without a case where it bites.
WORK: list[dict[str, Any]] = [
    # (decision key, title, assignee email, status, effort, tier)
    dict(
        d="hosting",
        t="Provision the Mumbai staging environment",
        who="meera@northwind.test",
        status="done",
        effort=8,
        tier="client",
    ),
    dict(
        d="hosting",
        t="Write the deployment runbook for on-prem installs",
        who="meera@northwind.test",
        status="done",
        effort=5,
        tier="client",
    ),
    dict(
        d="hosting",
        t="Harden the host firewall rules",
        who="arjun@northwind.test",
        status="in_progress",
        effort=3,
        tier="internal",
    ),
    dict(
        d="database",
        t="Enable the pgvector extension in every environment",
        who="meera@northwind.test",
        status="done",
        effort=2,
        tier="client",
    ),
    dict(
        d="database",
        t="Benchmark recall at 2M embeddings",
        who="meera@northwind.test",
        status="done",
        effort=5,
        tier="internal",
    ),
    dict(
        d="replica",
        t="Stand up the read replica",
        who="arjun@northwind.test",
        status="in_progress",
        effort=8,
        tier="internal",
    ),
    dict(
        d="replica",
        t="Route embedding search at the replica",
        who="meera@northwind.test",
        status="todo",
        effort=5,
        tier="internal",
    ),
    dict(
        d="replica",
        t="Replication lag alerting",
        who=None,
        status="todo",
        effort=3,
        tier="internal",
    ),
    dict(
        d="auth",
        t="Federate Keycloak against the client LDAP directory",
        who="meera@northwind.test",
        status="in_progress",
        effort=8,
        tier="client",
    ),
    dict(
        d="auth",
        t="Map Keycloak groups onto project roles",
        who="arjun@northwind.test",
        status="todo",
        effort=5,
        tier="client",
    ),
    dict(
        d="auth",
        t="Waiting on the client for the LDAP service account",
        who="priya@northwind.test",
        status="blocked",
        effort=2,
        tier="client",
    ),
    # Restricted: these two disappear for viewer, vendor and customer.
    dict(
        d="console",
        t="Remove the admin console from the v1 navigation",
        who="meera@northwind.test",
        status="done",
        effort=3,
        tier="restricted",
    ),
    dict(
        d="console",
        t="Re-plan v1.1 around the deferred console",
        who="priya@northwind.test",
        status="in_progress",
        effort=5,
        tier="restricted",
    ),
    # Standalone work, nothing to inherit from.
    dict(
        d=None,
        t="Quarterly dependency upgrade sweep",
        who="arjun@northwind.test",
        status="todo",
        effort=3,
        tier="internal",
    ),
    dict(
        d=None,
        t="Write the client-facing release note for v1",
        who=None,
        status="todo",
        effort=2,
        tier="client",
    ),
]

# A thread that only works because comments carry their own tier: the client
# asks in public, the team answers in public, and then says the real thing
# internally. One decision, one thread, two readings.
TALK: list[dict[str, Any]] = [
    dict(
        d="auth",
        who="ops@northwind.test",
        kind="question",
        tier="client",
        body="Will Keycloak federate against our existing LDAP directory, or does "
        "this mean a second place for us to manage accounts?",
    ),
    dict(
        d="auth",
        who="arjun@northwind.test",
        kind="comment",
        tier="client",
        reply_to=0,
        body="It federates. Your directory stays the source of truth and Keycloak "
        "reads from it — no second set of accounts to keep in step.",
    ),
    dict(
        d="auth",
        who="meera@northwind.test",
        kind="comment",
        tier="internal",
        body="Worth checking their LDAP schema before we promise a date on this. "
        "The last client's was non-standard enough to cost us most of a week.",
    ),
    dict(
        d="hosting",
        who="vendor@acme.test",
        kind="suggestion",
        tier="client",
        body="If you are running everything on their hardware anyway, consider "
        "pinning the base images — we have been bitten by unattended upgrades "
        "on air-gapped hosts before.",
    ),
    # Dev is a viewer, so his question has to hang off a client-tier decision.
    # Writing this against the internal "read replica" decision is the mistake
    # the gate catches: add_comment re-reads the decision through the gate, so
    # you cannot comment your way onto something you cannot see.
    dict(
        d="database",
        who="dev@northwind.test",
        kind="question",
        tier="client",
        body="Does using Postgres for this change anything for people writing "
        "queries, or is it transparent from the application side?",
    ),
    # Asked at client tier on a restricted decision: the server raises it to
    # restricted rather than refusing, and the response says so. The client
    # never sees this because they never see the decision it hangs off.
    dict(
        d="console",
        who="priya@northwind.test",
        kind="comment",
        tier="client",
        body="Keep the v1.1 date out of anything client-facing until the renewal "
        "conversation has actually happened.",
    ),
]


async def add_work_and_discussion(
    pool: Any, team: UUID, people: dict[str, UUID], decisions: dict[str, UUID]
) -> None:
    """Work items and comments, written through the real service, not SQL.

    Going through ``create_work_item`` and ``add_comment`` means the seed is
    subject to every rule the application is: the tier floor, the permission
    check, the reply inheritance. A seed that inserted rows directly could
    produce a database the application itself could never have created, and
    the first person to notice would be whoever demoed it.
    """
    created = 0
    for item in WORK:
        author = (
            people["priya@northwind.test"]
            if item["tier"] == "restricted"
            else people["meera@northwind.test"]
        )
        async with tenant_tx(pool, author) as conn:
            await create_work_item(
                conn,
                tenant_id=author,
                team_id=team,
                title=item["t"],
                decision_id=decisions[item["d"]] if item["d"] else None,
                assignee_tenant_id=people[item["who"]] if item["who"] else None,
                status=item["status"],
                tier=item["tier"],
                effort=item["effort"],
            )
            created += 1

    posted: list[dict[str, Any]] = []
    for note in TALK:
        who = people[note["who"]]
        parent = posted[note["reply_to"]]["id"] if "reply_to" in note else None
        async with tenant_tx(pool, who) as conn:
            posted.append(
                await add_comment(
                    conn,
                    tenant_id=who,
                    team_id=team,
                    decision_id=decisions[note["d"]],
                    body=note["body"],
                    tier=note["tier"],
                    kind=note["kind"],
                    parent_id=UUID(parent) if parent else None,
                )
            )

    print(f"  work: {created} tasks, {len(posted)} comments")


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reset", action="store_true", help="remove the demo project first")
    args = ap.parse_args()

    dsn = os.environ.get("MEM_MCP_SEED_DSN") or os.environ.get("MEM_MCP_DB_DSN")
    if not dsn:
        raise SystemExit(
            "Set MEM_MCP_SEED_DSN to a superuser DSN, e.g.\n"
            "  postgresql://postgres:postgres@localhost:5432/mem_mcp"
        )

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=5, init=_init_connection)
    assert pool is not None
    try:
        if args.reset:
            await reset(pool)
        team, _people = await build(pool)
    finally:
        await pool.close()

    print(f"\n  Project: {PROJECT}")
    print(f"  team_id: {team}\n")
    print("  Sign in at http://localhost:8081/login as any of these:\n")
    for email, (display, role, _legacy) in PEOPLE.items():
        print(f"    {display:<18} {role:<13} {email}")
    print(
        "\n  Start with Priya (owner) to see everything, then sign out and come back\n"
        "  as Northwind Ops (customer). The restricted decision disappears, and so do\n"
        "  its edge, its constraint, the two tasks hanging off it and the internal\n"
        "  half of the discussion - each removed in SQL before the page was built.\n"
    )


if __name__ == "__main__":
    asyncio.run(main())
