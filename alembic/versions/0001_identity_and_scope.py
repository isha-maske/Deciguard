"""Identity, scope and authority — Plane 0.

Creates the tables that answer two questions the rest of the system treats as
given: *who is this principal* and *what does that mean here*.

Two things in this file are load-bearing and easy to misread:

1.  ``blast_radius`` is a Postgres ENUM, not text. Enum values compare in
    declaration order, so the authority check is literally
    ``decision.radius > role.max_radius`` — the ladder from the architecture,
    expressed as one operator.

2.  In ``grants``, NULL means "any". This is what makes the authorisation
    scope two levels — (project, agent) — rather than a five-level path
    prefix, and it is what lets a teammate read a colleague's decisions in
    the same project. See Architecture v3.0 §2.

Revision ID: 0001
Revises:
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # The blast-radius ladder. Declaration order IS the ordering.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TYPE blast_radius AS ENUM (
            'local',         -- one file or function
            'module',        -- one module's internal design
            'service',       -- a component's external contract
            'architecture',  -- system-wide structure
            'contractual'    -- creates an external obligation
        )
        """)
    )

    op.execute(sa.text("CREATE TYPE grant_holder AS ENUM ('role', 'agent')"))

    # ------------------------------------------------------------------
    # Principals, projects, roles
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE principals (
            principal_id     TEXT PRIMARY KEY,
            external_subject TEXT UNIQUE NOT NULL,   -- the OIDC 'sub' claim
            display_name     TEXT NOT NULL,
            email            TEXT,
            active           BOOLEAN NOT NULL DEFAULT TRUE,
            created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )

    op.execute(
        sa.text("""
        CREATE TABLE projects (
            project_id TEXT PRIMARY KEY,
            name       TEXT NOT NULL,
            active     BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )

    op.execute(
        sa.text("""
        CREATE TABLE roles (
            role_id     TEXT PRIMARY KEY,
            description TEXT NOT NULL
        )
        """)
    )

    op.execute(
        sa.text("""
        CREATE TABLE principal_roles (
            principal_id   TEXT NOT NULL REFERENCES principals(principal_id),
            role_id        TEXT NOT NULL REFERENCES roles(role_id),
            effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
            effective_to   TIMESTAMPTZ,
            PRIMARY KEY (principal_id, role_id, effective_from)
        )
        """)
    )

    # ------------------------------------------------------------------
    # Agents. One human owner, always (Authentication Policy A3).
    # max_tier is the attenuation ceiling: an agent may never see deeper
    # than this, whatever its grants say.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE agents (
            agent_id        TEXT PRIMARY KEY,
            owner_principal TEXT NOT NULL REFERENCES principals(principal_id),
            display_name    TEXT NOT NULL,
            purpose         TEXT NOT NULL,
            max_tier        SMALLINT NOT NULL CHECK (max_tier BETWEEN 0 AND 4),
            max_radius      blast_radius NOT NULL,
            status          TEXT NOT NULL DEFAULT 'requested'
                            CHECK (status IN ('requested','approved','active',
                                              'suspended','revoked','archived')),
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at      TIMESTAMPTZ
        )
        """)
    )
    op.execute(sa.text("CREATE INDEX agents_owner_idx ON agents(owner_principal)"))

    # ------------------------------------------------------------------
    # Authority registry — WRITE authority, temporally versioned so a
    # decision can be judged against the authority that existed when it
    # was signed, not the authority that exists today.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE authority_registry (
            role_id          TEXT NOT NULL REFERENCES roles(role_id),
            max_blast_radius blast_radius NOT NULL,
            effective_from   TIMESTAMPTZ NOT NULL DEFAULT now(),
            effective_to     TIMESTAMPTZ,
            PRIMARY KEY (role_id, effective_from)
        )
        """)
    )

    # ------------------------------------------------------------------
    # Grants — READ authorisation. One row is one rule.
    # NULL project_id = any project. NULL agent_id = any agent.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE grants (
            grant_id       BIGSERIAL PRIMARY KEY,
            holder_kind    grant_holder NOT NULL,
            holder_id      TEXT NOT NULL,       -- role_id or agent_id
            project_id     TEXT REFERENCES projects(project_id),
            agent_id       TEXT REFERENCES agents(agent_id),
            max_tier       SMALLINT NOT NULL CHECK (max_tier BETWEEN 0 AND 4),
            effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
            effective_to   TIMESTAMPTZ
        )
        """)
    )
    op.execute(sa.text("CREATE INDEX grants_holder_idx ON grants(holder_kind, holder_id)"))

    # ------------------------------------------------------------------
    # Seed: the five application roles.
    #
    # NOTE these are DeciGuard roles — what a person IS. They are not
    # PostgreSQL roles; those are created in 0003 and exist to separate the
    # application's own privileges. Do not confuse the two.
    #
    # Authority (what you may DECIDE) and visibility (what you may SEE) are
    # independent axes. A manager may commit the company contractually but
    # has no need of security detail; an admin may read everything but has
    # no business signing a client contract. That independence is the point
    # of having two axes, and this seed is where it becomes concrete.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        INSERT INTO roles (role_id, description) VALUES
          ('client',         'External client contact. Sees outcomes, never reasoning.'),
          ('developer',      'Delivery team member. Full reasoning on their projects.'),
          ('manager',        'Delivery manager. Commits the organisation; full reasoning.'),
          ('marketing_head', 'Marketing lead. Decisions and outcomes, not engineering reasoning.'),
          ('admin',          'System administrator. Reads everything, including flags and audit.')
        """)
    )

    op.execute(
        sa.text("""
        INSERT INTO authority_registry (role_id, max_blast_radius) VALUES
          ('client',         'local'),
          ('developer',      'module'),
          ('marketing_head', 'service'),
          ('admin',          'architecture'),
          ('manager',        'contractual')
        """)
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS grants"))
    op.execute(sa.text("DROP TABLE IF EXISTS authority_registry"))
    op.execute(sa.text("DROP TABLE IF EXISTS agents"))
    op.execute(sa.text("DROP TABLE IF EXISTS principal_roles"))
    op.execute(sa.text("DROP TABLE IF EXISTS roles"))
    op.execute(sa.text("DROP TABLE IF EXISTS projects"))
    op.execute(sa.text("DROP TABLE IF EXISTS principals"))
    op.execute(sa.text("DROP TYPE IF EXISTS grant_holder"))
    op.execute(sa.text("DROP TYPE IF EXISTS blast_radius"))
