"""DeciGuard: retained transcripts + a real decision graph.

Migration 0046 gave the governance layer its spine: candidates, signed
decisions, a ledger, an access log. Two things it left open are what this
migration closes.

**Retained transcripts.** An evidence span carries ``turn_hash``, and
``capture.verify_span`` exists to check it — but nothing ever retained the
turn, so ``verify_span`` could never be called and the hash was decoration.
Worse, the hash made the capture path unusable by the one caller it was
designed for: a language model cannot compute SHA-256, so an agent asked to
fill in ``turn_hash`` can only guess. ``conversation_turns`` fixes both. The
agent sends the verbatim turn text, the *server* hashes it, and a span is
verified against the retained turn before a candidate is accepted. The AI may
still be wrong about what a decision means; it can no longer be wrong about
what was said.

**A real graph.** 0046 allowed exactly one edge kind, ``SUPERSEDE``, which
makes the store a version chain rather than a graph: "which decisions does this
one depend on", "what conflicts with it", "what else did this constraint shape"
had no representation. This migration widens ``decision_edges.kind`` and
promotes constraints from a JSONB list on one row to nodes in their own right,
so a constraint can be followed to every decision it shaped.

Visibility is deliberately NOT stored on the new tables. An edge is visible
when both of its endpoints are, and a constraint when at least one decision it
touches is — both derived in the gate (invariant I12). Storing a second,
independent tier on an edge would be a second thing to get wrong.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0047_deciguard_capture_graph"
down_revision = "0046_deciguard_governance"
branch_labels = None
depends_on = None

_MEMBER = "can_access_team_resource(safe_current_tenant_id(), NULL::uuid, team_id)"

# 'new_decision_id' is the SUBJECT of the edge and 'old_decision_id' the OBJECT,
# read left to right: new SUPERSEDES old, new DEPENDS_ON old, new REFINES old.
# The column names are inherited from 0046 and kept on purpose — renaming them
# would touch the gate's read path and the committed ledger for a cosmetic win.
_EDGE_KINDS = "('SUPERSEDE','DEPENDS_ON','REFINES','CONFLICTS_WITH','IMPLEMENTS','INFORMED_BY')"

_NEW_TABLES = (
    "conversation_turns",
    "decision_constraint_links",
    "decision_constraints",
)


def _rls(table: str, *, insert_check: str | None = None, allow_update: bool = False) -> None:
    """Same shape as 0046's helper: deny by default, membership to read."""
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
    # ------------------------------------------------------- retained transcript
    # Append-only, like the decisions themselves. A turn that could be edited
    # after a decision cited it would make the signature worthless: you could
    # rewrite history into agreeing with whatever was signed.
    op.execute(
        sa.text("""
        CREATE TABLE conversation_turns (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            conversation_id TEXT NOT NULL CHECK (length(conversation_id) BETWEEN 1 AND 200),
            turn_index INTEGER NOT NULL CHECK (turn_index >= 0),
            speaker TEXT NOT NULL CHECK (speaker IN ('user','assistant','system','tool')),
            text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 200000),
            turn_hash TEXT NOT NULL CHECK (turn_hash ~ '^[0-9a-f]{64}$'),
            source TEXT NOT NULL DEFAULT 'mcp' CHECK (source IN ('mcp','paste','import')),
            captured_by_tenant_id UUID NOT NULL,
            captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (team_id, conversation_id, turn_index)
        )
        """)
    )
    op.execute(
        sa.text(
            "CREATE INDEX conversation_turns_convo_idx "
            "ON conversation_turns (team_id, conversation_id, turn_index)"
        )
    )

    # ------------------------------------------------------------ wider edges
    # 0046 pinned kind to 'SUPERSEDE' and made (old_decision_id, kind) unique.
    # The uniqueness is right for SUPERSEDE — a decision is superseded once —
    # and wrong for everything else: a decision may depend on many others.
    op.execute(
        sa.text("ALTER TABLE decision_edges DROP CONSTRAINT IF EXISTS decision_edges_kind_check")
    )
    op.execute(
        sa.text(
            f"ALTER TABLE decision_edges ADD CONSTRAINT decision_edges_kind_check "
            f"CHECK (kind IN {_EDGE_KINDS})"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE decision_edges "
            "DROP CONSTRAINT IF EXISTS decision_edges_old_decision_id_kind_key"
        )
    )
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX decision_edges_one_supersede_idx "
            "ON decision_edges (old_decision_id) WHERE kind = 'SUPERSEDE'"
        )
    )
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX decision_edges_unique_idx "
            "ON decision_edges (new_decision_id, old_decision_id, kind)"
        )
    )
    # No self-loop check is added here: 0046 already carries an anonymous
    # CHECK (new_decision_id <> old_decision_id), and it holds for every kind.
    op.execute(
        sa.text(
            "CREATE INDEX decision_edges_subject_idx ON decision_edges (team_id, new_decision_id)"
        )
    )

    # The ledger only knew about 'commit'. Adding an edge after the fact is a
    # governed act too — a signer asserting something about two signed records
    # — so it needs its own ledger event rather than being invisible.
    op.execute(
        sa.text("ALTER TABLE decision_ledger DROP CONSTRAINT IF EXISTS decision_ledger_event_check")
    )
    op.execute(
        sa.text(
            "ALTER TABLE decision_ledger ADD CONSTRAINT decision_ledger_event_check "
            "CHECK (event IN ('commit','link'))"
        )
    )

    # Edges a candidate asks for, signed together with the decision itself.
    # An agent may propose that this decision depends on that one; only the
    # human signature turns the proposal into an edge, in the same transaction
    # that creates the decision (I4). There is no path by which an agent writes
    # an edge, which is the same rule decisions already live under.
    op.execute(
        sa.text(
            "ALTER TABLE decision_candidates " "ADD COLUMN links JSONB NOT NULL DEFAULT '[]'::jsonb"
        )
    )

    # ------------------------------------------------------- constraint nodes
    # A constraint written on a decision is already stored in decisions.constraints.
    # That answers "what shaped this decision" and cannot answer the reverse,
    # "what did this constraint shape" — which is the question that makes a
    # constraint worth recording at all. norm_label is the dedupe key so that
    # "Must run on-prem" and "must run on-prem " are one node, not two.
    op.execute(
        sa.text("""
        CREATE TABLE decision_constraints (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            label TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 300),
            norm_label TEXT NOT NULL CHECK (length(norm_label) BETWEEN 1 AND 300),
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (team_id, norm_label)
        )
        """)
    )
    op.execute(
        sa.text("""
        CREATE TABLE decision_constraint_links (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            decision_id UUID NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
            constraint_id UUID NOT NULL REFERENCES decision_constraints(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (decision_id, constraint_id)
        )
        """)
    )
    op.execute(
        sa.text(
            "CREATE INDEX decision_constraint_links_constraint_idx "
            "ON decision_constraint_links (team_id, constraint_id)"
        )
    )

    # ---------------------------------------------------------------- grants
    # Same trap as 0046: production runs ALTER DEFAULT PRIVILEGES granting
    # UPDATE and DELETE on new tables to mem_app. Revoke first, then grant
    # exactly what each table needs.
    for table in _NEW_TABLES:
        op.execute(sa.text(f"REVOKE ALL ON {table} FROM mem_app"))
        op.execute(sa.text(f"GRANT SELECT, INSERT ON {table} TO mem_app"))

    # ---------------------------------------------------------------- RLS
    _rls("conversation_turns")
    _rls("decision_constraints")
    _rls("decision_constraint_links")


def downgrade() -> None:
    # Going back to 0046 narrows decision_edges.kind to SUPERSEDE again, so any
    # DEPENDS_ON / REFINES / CONFLICTS_WITH edge in the table would have to be
    # deleted for the CHECK to hold. Those edges are signed governance records
    # with ledger entries behind them. A migration that quietly deleted them to
    # make its own constraint fit would be destroying exactly the history this
    # system exists to keep -- and the Postgres error you would otherwise get
    # ("check constraint is violated by some row") names neither the cause nor
    # the remedy. So: refuse, and say what to do.
    extra = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM decision_edges WHERE kind <> 'SUPERSEDE'"))
        .scalar()
    )
    if extra:
        raise RuntimeError(
            f"Refusing to downgrade: {extra} non-SUPERSEDE edge(s) exist, and 0046's "
            "schema cannot hold them. Downgrading would delete signed governance "
            "records. Remove them deliberately first if that is really what you "
            "want:\n"
            "    DELETE FROM decision_edges WHERE kind <> 'SUPERSEDE';\n"
            "(their ledger entries stay, so the deletion remains visible in the audit "
            "trail — which is the point.)"
        )

    for table in _NEW_TABLES:
        op.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
    op.execute(sa.text("ALTER TABLE decision_candidates DROP COLUMN IF EXISTS links"))
    op.execute(
        sa.text("ALTER TABLE decision_ledger DROP CONSTRAINT IF EXISTS decision_ledger_event_check")
    )
    op.execute(
        sa.text(
            "ALTER TABLE decision_ledger ADD CONSTRAINT decision_ledger_event_check "
            "CHECK (event IN ('commit'))"
        )
    )
    op.execute(sa.text("DROP INDEX IF EXISTS decision_edges_subject_idx"))
    op.execute(sa.text("DROP INDEX IF EXISTS decision_edges_unique_idx"))
    op.execute(sa.text("DROP INDEX IF EXISTS decision_edges_one_supersede_idx"))
    op.execute(
        sa.text("ALTER TABLE decision_edges DROP CONSTRAINT IF EXISTS decision_edges_kind_check")
    )
    op.execute(
        sa.text(
            "ALTER TABLE decision_edges ADD CONSTRAINT decision_edges_kind_check "
            "CHECK (kind = 'SUPERSEDE')"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE decision_edges "
            "ADD CONSTRAINT decision_edges_old_decision_id_kind_key "
            "UNIQUE (old_decision_id, kind)"
        )
    )
