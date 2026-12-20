"""DeciGuard governance layer: authority grants, decision workflow, append-only graph.

Revision ID: 0046_deciguard_governance
Revises: 0045_fix_turn_backfill
Create Date: 2026-10-07

Adds (all team-scoped; a team is a "project"):

* authority_grants      role -> max blast radius, time-versioned (valid_from/valid_to)
* decision_candidates   the Candidate Store: unsigned drafts with a state machine
* decisions             append-only graph store (no UPDATE / DELETE grant)
* decision_edges        append-only SUPERSEDE edges (a changed mind is history)
* decision_ledger       append-only commit record, written in the commit transaction
* decision_access_log   append-only record of every read through the Hard Gate
* project_status        current completion state, read through the Hard Gate

Invariant I5 is enforced here, in the database: mem_app has no UPDATE or
DELETE privilege on decisions / decision_edges / decision_ledger /
decision_access_log. RLS scopes every row to the caller's team access.
"""

import sqlalchemy as sa

from alembic import op

revision = "0046_deciguard_governance"
down_revision = "0045_fix_turn_backfill"
branch_labels = None
depends_on = None

_TIERS = "('client','internal','restricted')"
_MEMBER = "can_access_team_resource(safe_current_tenant_id(), NULL::uuid, team_id)"

_ALL_TABLES = (
    "authority_grants",
    "decision_candidates",
    "decisions",
    "decision_edges",
    "decision_ledger",
    "decision_access_log",
    "project_status",
)


def _rls(table: str, *, insert_check: str | None = None, allow_update: bool = False) -> None:
    op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
    op.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    op.execute(
        sa.text(f"CREATE POLICY {table}_select ON {table} FOR SELECT TO mem_app USING ({_MEMBER})")
    )
    check = insert_check or _MEMBER
    op.execute(
        sa.text(
            f"CREATE POLICY {table}_insert ON {table} FOR INSERT TO mem_app WITH CHECK ({check})"
        )
    )
    if allow_update:
        op.execute(
            sa.text(
                f"CREATE POLICY {table}_update ON {table} FOR UPDATE TO mem_app "
                f"USING ({_MEMBER}) WITH CHECK ({_MEMBER})"
            )
        )


def upgrade() -> None:
    # ---------------------------------------------------------------- authority
    op.execute(
        sa.text("""
        CREATE TABLE authority_grants (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            role_key TEXT NOT NULL,
            max_blast_radius INTEGER NOT NULL CHECK (max_blast_radius >= 0),
            valid_from TIMESTAMPTZ NOT NULL,
            valid_to TIMESTAMPTZ,
            created_by_tenant_id UUID NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (valid_to IS NULL OR valid_to > valid_from)
        )
        """)
    )
    # At most one open (valid_to IS NULL) grant per team + role.
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX authority_grants_one_open "
            "ON authority_grants (team_id, role_key) WHERE valid_to IS NULL"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX authority_grants_lookup "
            "ON authority_grants (team_id, role_key, valid_from)"
        )
    )

    # ---------------------------------------------------------------- candidates
    op.execute(
        sa.text(f"""
        CREATE TABLE decision_candidates (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            state TEXT NOT NULL CHECK (
                state IN ('draft','proposed','under_review','rejected','expired','committed')
            ),
            title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            alternatives JSONB NOT NULL DEFAULT '[]'::jsonb,
            constraints JSONB NOT NULL DEFAULT '[]'::jsonb,
            reasoning TEXT NOT NULL DEFAULT '',
            choice TEXT NOT NULL CHECK (length(choice) BETWEEN 1 AND 20000),
            evidence JSONB NOT NULL CHECK (jsonb_array_length(evidence) >= 1),
            proposed_tier TEXT NOT NULL CHECK (proposed_tier IN {_TIERS}),
            chosen_tier TEXT CHECK (chosen_tier IN {_TIERS}),
            field_tiers JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            blast_radius INTEGER NOT NULL DEFAULT 0 CHECK (blast_radius >= 0),
            supersedes_decision_id UUID,
            proposer_tenant_id UUID NOT NULL,
            proposer_kind TEXT NOT NULL DEFAULT 'human' CHECK (proposer_kind IN ('human','agent')),
            reviewer_tenant_id UUID,
            rejected_reason TEXT,
            decision_id UUID,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL DEFAULT (now() + interval '7 days')
        )
        """)
    )
    op.execute(
        sa.text(
            "CREATE INDEX decision_candidates_team_state ON decision_candidates (team_id, state)"
        )
    )

    # ---------------------------------------------------------------- decisions
    op.execute(
        sa.text(f"""
        CREATE TABLE decisions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            candidate_id UUID NOT NULL UNIQUE REFERENCES decision_candidates(id),
            title TEXT NOT NULL,
            alternatives JSONB NOT NULL,
            constraints JSONB NOT NULL,
            reasoning TEXT NOT NULL,
            choice TEXT NOT NULL,
            evidence JSONB NOT NULL CHECK (jsonb_array_length(evidence) >= 1),
            tier TEXT NOT NULL CHECK (tier IN {_TIERS}),
            field_tiers JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            blast_radius INTEGER NOT NULL CHECK (blast_radius >= 0),
            authority_flag BOOLEAN NOT NULL,
            authority_detail JSONB NOT NULL,
            tier_flag BOOLEAN NOT NULL,
            tier_detail JSONB NOT NULL,
            content_hash TEXT NOT NULL,
            proposer_tenant_id UUID NOT NULL,
            signed_by_tenant_id UUID NOT NULL,
            signer_role_key TEXT NOT NULL,
            signed_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )
    op.execute(sa.text("CREATE INDEX decisions_team_signed ON decisions (team_id, signed_at DESC)"))
    op.execute(sa.text("CREATE INDEX decisions_team_hash ON decisions (team_id, content_hash)"))

    op.execute(
        sa.text("""
        CREATE TABLE decision_edges (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            new_decision_id UUID NOT NULL REFERENCES decisions(id),
            old_decision_id UUID NOT NULL REFERENCES decisions(id),
            kind TEXT NOT NULL CHECK (kind = 'SUPERSEDE'),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (new_decision_id <> old_decision_id),
            UNIQUE (old_decision_id, kind)
        )
        """)
    )

    op.execute(
        sa.text("""
        CREATE TABLE decision_ledger (
            id BIGSERIAL PRIMARY KEY,
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            decision_id UUID NOT NULL REFERENCES decisions(id),
            event TEXT NOT NULL CHECK (event IN ('commit')),
            actor_tenant_id UUID NOT NULL,
            detail JSONB NOT NULL DEFAULT '{}'::jsonb,
            at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )

    op.execute(
        sa.text("""
        CREATE TABLE decision_access_log (
            id BIGSERIAL PRIMARY KEY,
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            reader_tenant_id UUID NOT NULL,
            role_key TEXT NOT NULL,
            action TEXT NOT NULL,
            decision_ids UUID[] NOT NULL DEFAULT '{}',
            tier_ceiling TEXT NOT NULL,
            fields_withheld TEXT[] NOT NULL DEFAULT '{}',
            rows_withheld INTEGER NOT NULL DEFAULT 0,
            at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )

    op.execute(
        sa.text("""
        CREATE TABLE project_status (
            team_id UUID PRIMARY KEY REFERENCES teams(id) ON DELETE CASCADE,
            completed BOOLEAN NOT NULL DEFAULT false,
            summary TEXT NOT NULL DEFAULT '',
            open_items JSONB NOT NULL DEFAULT '[]'::jsonb,
            updated_by_tenant_id UUID,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )

    # ---------------------------------------------------------------- grants
    # Mutable: candidates (state machine), authority grants (closing valid_to),
    # project status (current state).
    # None of them is ever deleted by the app (authority history must survive).
    for table in ("authority_grants", "decision_candidates", "project_status"):
        op.execute(sa.text(f"REVOKE ALL ON {table} FROM mem_app"))
        op.execute(sa.text(f"GRANT SELECT, INSERT, UPDATE ON {table} TO mem_app"))
    # Append-only (I5): no UPDATE, no DELETE. The REVOKE matters: production runs
    # `ALTER DEFAULT PRIVILEGES ... GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mem_app`,
    # which would otherwise hand mem_app write access to these tables at creation time.
    for table in ("decisions", "decision_edges", "decision_ledger", "decision_access_log"):
        op.execute(sa.text(f"REVOKE ALL ON {table} FROM mem_app"))
        op.execute(sa.text(f"GRANT SELECT, INSERT ON {table} TO mem_app"))
    op.execute(
        sa.text(
            "GRANT USAGE, SELECT ON SEQUENCE decision_ledger_id_seq, "
            "decision_access_log_id_seq TO mem_app"
        )
    )

    # ---------------------------------------------------------------- RLS
    _rls("authority_grants", allow_update=True)
    _rls("decision_candidates", allow_update=True)
    _rls("project_status", allow_update=True)
    _rls("decisions")
    _rls("decision_edges")
    _rls("decision_ledger")
    _rls(
        "decision_access_log",
        insert_check=f"{_MEMBER} AND reader_tenant_id = safe_current_tenant_id()",
    )


def downgrade() -> None:
    for table in reversed(_ALL_TABLES):
        op.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
