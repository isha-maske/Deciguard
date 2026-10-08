"""Decisions, ledger and field sensitivity — Plane 2.

The ledger is the source of truth; the decision graph is a projection of it.
That ordering is what makes an unlogged write impossible rather than merely
discouraged: a decision row carries ``ledger_seq``, so it cannot exist
without the ledger entry that produced it.

``base_tier`` is enforced by a deferred constraint trigger rather than by
application code. The rule — a decision's *existence* cannot be more secret
than its most secret field — is the one consistency rule that silently breaks
the row filter if violated, so it belongs where no code path can forget it.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # The ledger. Append-only, hash-chained, the source of truth.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE ledger (
            seq          BIGSERIAL PRIMARY KEY,
            record_id    TEXT NOT NULL,
            payload      JSONB NOT NULL,
            principal_id TEXT NOT NULL REFERENCES principals(principal_id),
            committed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            prev_hash    TEXT NOT NULL,
            this_hash    TEXT NOT NULL UNIQUE
        )
        """)
    )

    # ------------------------------------------------------------------
    # Decisions. project_id and agent_id are denormalised here on purpose:
    # the scope predicate is the most security-critical clause in the
    # system and must be a plain indexed comparison on the table being
    # filtered, never a join a future developer might forget. Make the safe
    # query the easy query.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE decisions (
            decision_id           TEXT PRIMARY KEY,
            project_id            TEXT NOT NULL REFERENCES projects(project_id),
            agent_id              TEXT REFERENCES agents(agent_id),  -- NULL = human-only session
            session_id            TEXT NOT NULL,
            signed_by             TEXT NOT NULL REFERENCES principals(principal_id),
            signed_at             TIMESTAMPTZ NOT NULL,
            base_tier             SMALLINT NOT NULL CHECK (base_tier BETWEEN 0 AND 4),

            statement             TEXT NOT NULL,
            chosen_option         TEXT NOT NULL,
            rationale             TEXT,

            -- declared by the signer; proposed independently by extraction.
            -- A mismatch raises an Authority Flag (Authentication Policy
            -- review, finding B/3): the flag's input must not be controlled
            -- by the person being flagged.
            blast_radius_declared blast_radius NOT NULL,
            blast_radius_proposed blast_radius,

            supersedes            TEXT REFERENCES decisions(decision_id),
            is_current            BOOLEAN NOT NULL DEFAULT TRUE,
            ledger_seq            BIGINT NOT NULL REFERENCES ledger(seq)
        )
        """)
    )
    op.execute(
        sa.text("""
        CREATE INDEX decisions_scope_idx
            ON decisions (project_id, agent_id, base_tier)
            WHERE is_current = TRUE
        """)
    )
    op.execute(sa.text("CREATE INDEX decisions_supersedes_idx ON decisions(supersedes)"))

    # ------------------------------------------------------------------
    # Per-field tiers live in their own table so the gate can build its
    # projection from metadata alone — it never has to load the sensitive
    # value in order to discover that the value is sensitive.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE field_sensitivity (
            decision_id   TEXT NOT NULL REFERENCES decisions(decision_id),
            field_name    TEXT NOT NULL,
            tier          SMALLINT NOT NULL CHECK (tier BETWEEN 0 AND 4),
            tier_proposed SMALLINT CHECK (tier_proposed BETWEEN 0 AND 4),
            source        TEXT NOT NULL CHECK (source IN ('rule','model','human')),
            PRIMARY KEY (decision_id, field_name)
        )
        """)
    )

    op.execute(
        sa.text("""
        CREATE TABLE alternatives (
            alt_id           BIGSERIAL PRIMARY KEY,
            decision_id      TEXT NOT NULL REFERENCES decisions(decision_id),
            option           TEXT NOT NULL,
            rejected_because TEXT,
            tier             SMALLINT NOT NULL CHECK (tier BETWEEN 0 AND 4)
        )
        """)
    )
    op.execute(sa.text("CREATE INDEX alternatives_decision_idx ON alternatives(decision_id, tier)"))

    # ------------------------------------------------------------------
    # Evidence spans. Without these, 'provenance' means signature metadata
    # and a signed record cannot be audited, only trusted. The turn hash is
    # what makes a single claim checkable against the retained transcript.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE evidence_spans (
            span_id         BIGSERIAL PRIMARY KEY,
            decision_id     TEXT NOT NULL REFERENCES decisions(decision_id),
            claim_path      TEXT NOT NULL,   -- e.g. decision.alternatives[0].rejected_because
            quote           TEXT NOT NULL,
            conversation_id TEXT NOT NULL,
            turn_index      INT NOT NULL,
            turn_hash       TEXT NOT NULL
        )
        """)
    )
    op.execute(sa.text("CREATE INDEX evidence_decision_idx ON evidence_spans(decision_id)"))

    # ------------------------------------------------------------------
    # Audit of reads. Separate from the ledger: different lifecycle,
    # different volume, different retention.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE TABLE access_log (
            access_id           BIGSERIAL PRIMARY KEY,
            principal_id        TEXT,
            agent_id            TEXT,
            consumer_type       TEXT NOT NULL CHECK (consumer_type IN ('human','agent')),
            decision_id         TEXT,
            granted_tier        SMALLINT,
            fields_withheld     INT NOT NULL DEFAULT 0,
            rows_scope_filtered INT NOT NULL DEFAULT 0,
            accessed_at         TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )

    # ------------------------------------------------------------------
    # base_tier = MIN(field tier). Deferred so one transaction may insert
    # the decision and its fields in any order.
    # ------------------------------------------------------------------
    op.execute(
        sa.text("""
        CREATE FUNCTION check_base_tier() RETURNS trigger AS $$
        DECLARE min_field_tier SMALLINT; declared SMALLINT;
        BEGIN
            SELECT MIN(tier) INTO min_field_tier
              FROM field_sensitivity WHERE decision_id = NEW.decision_id;
            SELECT base_tier INTO declared
              FROM decisions WHERE decision_id = NEW.decision_id;

            IF min_field_tier IS NOT NULL AND declared IS DISTINCT FROM min_field_tier THEN
                RAISE EXCEPTION
                  'base_tier for % must equal MIN(field tier) = %, got %',
                  NEW.decision_id, min_field_tier, declared;
            END IF;
            RETURN NULL;
        END $$ LANGUAGE plpgsql
        """)
    )
    op.execute(
        sa.text("""
        CREATE CONSTRAINT TRIGGER trg_base_tier
            AFTER INSERT ON field_sensitivity
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION check_base_tier()
        """)
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_base_tier ON field_sensitivity"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS check_base_tier()"))
    op.execute(sa.text("DROP TABLE IF EXISTS access_log"))
    op.execute(sa.text("DROP TABLE IF EXISTS evidence_spans"))
    op.execute(sa.text("DROP TABLE IF EXISTS alternatives"))
    op.execute(sa.text("DROP TABLE IF EXISTS field_sensitivity"))
    op.execute(sa.text("DROP TABLE IF EXISTS decisions"))
    op.execute(sa.text("DROP TABLE IF EXISTS ledger"))
