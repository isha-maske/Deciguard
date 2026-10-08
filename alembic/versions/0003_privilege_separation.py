"""Privilege separation — invariants I2 and I5, enforced by PostgreSQL.

This is the migration that stops two architectural promises from being
promises.

*   **I5, append-only.** The commit role is granted SELECT and INSERT on the
    decision tables and nothing else. There is no UPDATE privilege and no
    DELETE privilege to forget to avoid. "We never call update" is a
    convention; "the application has no UPDATE privilege on that table" is a
    property of the database.

*   **I2, capture cannot write.** The capture role is granted nothing at all
    on the decision tables — it cannot even read them. Capture stages
    candidates and stops; the commit is initiated by the confirmation layer
    once a human has signed.

These are PostgreSQL roles — privilege templates for the application's own
connections. They are NOT the DeciGuard roles (client, developer, manager,
admin, marketing_head), which live in the ``roles`` table and describe what a
*person* is. Keeping the two apart matters: a database role per end user
would not scale and would break connection pooling.

Created NOLOGIN. Tests exercise them with ``SET ROLE``; Step 6 gives the
application its own login users mapped to these.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

ROLES = ("deciguard_capture", "deciguard_commit", "deciguard_gate")


def upgrade() -> None:
    # Roles are cluster-level, so creation must be idempotent: a second
    # database in the same cluster would otherwise fail here.
    for role in ROLES:
        op.execute(
            sa.text(f"""
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                    CREATE ROLE {role} NOLOGIN;
                END IF;
            END $$
            """)
        )

    # ------------------------------------------------------------------
    # capture — Plane 1. Stages candidates only.
    # Deliberately granted nothing on decisions, ledger or field_sensitivity.
    # The empty grant list IS the invariant.
    # ------------------------------------------------------------------
    op.execute(sa.text("GRANT USAGE ON SCHEMA public TO deciguard_capture"))

    # ------------------------------------------------------------------
    # commit — the write path. INSERT only. No UPDATE. No DELETE. Ever.
    # ------------------------------------------------------------------
    op.execute(sa.text("GRANT USAGE ON SCHEMA public TO deciguard_commit"))
    op.execute(
        sa.text("""
        GRANT SELECT, INSERT ON
            ledger, decisions, field_sensitivity, alternatives, evidence_spans
        TO deciguard_commit
        """)
    )
    op.execute(
        sa.text("""
        GRANT SELECT ON
            principals, projects, roles, principal_roles,
            agents, grants, authority_registry
        TO deciguard_commit
        """)
    )
    op.execute(
        sa.text("""
        GRANT USAGE, SELECT ON SEQUENCE
            ledger_seq_seq, alternatives_alt_id_seq, evidence_spans_span_id_seq
        TO deciguard_commit
        """)
    )

    # ------------------------------------------------------------------
    # gate — the read path. SELECT only, plus its own audit trail.
    # The Hard Gate connects as this role and nothing else does.
    # ------------------------------------------------------------------
    op.execute(sa.text("GRANT USAGE ON SCHEMA public TO deciguard_gate"))
    op.execute(
        sa.text("""
        GRANT SELECT ON
            decisions, field_sensitivity, alternatives, evidence_spans,
            principals, projects, roles, principal_roles,
            agents, grants, authority_registry
        TO deciguard_gate
        """)
    )
    op.execute(sa.text("GRANT SELECT, INSERT ON access_log TO deciguard_gate"))
    op.execute(
        sa.text("GRANT USAGE, SELECT ON SEQUENCE access_log_access_id_seq TO deciguard_gate")
    )


def downgrade() -> None:
    """Revoke this database's grants, but do NOT drop the roles.

    PostgreSQL roles are cluster-level, not database-level. A role may hold
    privileges in other databases in the same cluster, and ``DROP ROLE`` then
    fails with "role cannot be dropped because some objects depend on it" —
    which is what happened the first time this migration was reversed.

    A per-database migration has no business deleting a cluster-level object,
    so this downgrade undoes exactly what the upgrade granted and leaves the
    roles in place. ``upgrade()`` creates them idempotently, so re-applying is
    safe.
    """
    for role in ROLES:
        op.execute(sa.text(f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM {role}"))
        op.execute(sa.text(f"REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM {role}"))
        op.execute(sa.text(f"REVOKE ALL PRIVILEGES ON SCHEMA public FROM {role}"))
