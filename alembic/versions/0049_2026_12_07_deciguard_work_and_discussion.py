"""Work items and decision discussion: what a decision caused, and what people said about it.

Two things the graph could not previously answer.

**What happened next.** A signed decision is a commitment, and a commitment
creates work. Until now the system recorded the commitment and lost the work,
so "how is this project going" had no answer anywhere in it — the one question
every owner actually asks. ``work_items`` closes that: a task, optionally
hanging off the decision that caused it, assigned to someone, with a weight so
progress can be measured in effort rather than in row counts.

**What people said.** A client who can see a decision has, until now, no way
to respond to it except outside the system, where the response is not governed
and not attached to anything. ``decision_comments`` gives them a thread on the
decision itself.

Both tables carry a tier, and both are subject to a new invariant.

    **I13 — derived rows inherit the visibility of what they derive from.**
    A work item attached to a decision is visible only when that decision is.
    A comment on a decision is visible only when that decision is. The row's
    own tier can make it *more* restricted and never less.

This is I12 (an edge needs both endpoints visible) applied to the two new
kinds of thing that point at a decision. Without it the leak is immediate and
embarrassing: a client cannot see the restricted decision to cut the admin
console, but can see a task called "remove admin console nav entry" assigned
to Meera and 60% done, and has learned the decision anyway. Structure around a
secret is not neutral; it is a description of the secret.

The comment tier does more work than it looks. A thread is a single object
with per-row visibility, so the client's question and the team's internal
answer live in the same place while reaching different people. The client asks
"why was the March date chosen?", the team replies internally "because their
renewal is in March and we don't want to say so", and the client sees their
own question and the client-tier reply only. One thread, two readings, no
second system to keep in sync — and nobody has to remember to take the
conversation elsewhere, which is the step that always gets forgotten.

A comment is append-only, like everything else in the graph's history. You
cannot edit what you said about a decision any more than you can edit the
decision. A work item is **not** append-only — it is a live object whose whole
purpose is to move from todo to done — and that difference is deliberate:
``work_items`` is not part of the governed record, it is operational state
that the governed record is allowed to cast a shadow over.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0049_deciguard_work_comments"
down_revision = "0048_deciguard_memory_bridge"
branch_labels = None
depends_on = None

_TIERS = "('client','internal','restricted')"
_MEMBER = "can_access_team_resource(safe_current_tenant_id(), NULL::uuid, team_id)"
_STATUSES = "('todo','in_progress','blocked','done')"


def upgrade() -> None:
    # ------------------------------------------------------------- work items
    #
    # `effort` exists so that "percentage done" can mean something. Counting
    # rows makes a three-week migration and a one-line copy edit equal, which
    # produces a progress bar that moves fastest when the least is happening.
    # The scale is deliberately small and coarse (1-13, Fibonacci-ish by
    # convention, not enforced) because the alternative is hours, and hours
    # invite a precision the estimate does not have.
    op.execute(
        sa.text(f"""
        CREATE TABLE work_items (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            decision_id UUID REFERENCES decisions(id) ON DELETE SET NULL,
            title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'todo' CHECK (status IN {_STATUSES}),
            tier TEXT NOT NULL DEFAULT 'internal' CHECK (tier IN {_TIERS}),
            effort SMALLINT NOT NULL DEFAULT 1 CHECK (effort BETWEEN 1 AND 13),
            assignee_tenant_id UUID,
            created_by_tenant_id UUID NOT NULL,
            due_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at TIMESTAMPTZ,
            -- A done item has a completion time and nothing else does. Kept as
            -- a CHECK rather than a convention because the dashboard divides
            -- by it, and a silently-null completed_at on a done row shows up
            -- as a throughput chart that is quietly wrong rather than broken.
            CHECK ((status = 'done') = (completed_at IS NOT NULL))
        )
        """)
    )
    op.execute(
        sa.text(
            "CREATE INDEX work_items_team_status ON work_items (team_id, status, updated_at DESC)"
        )
    )
    op.execute(
        sa.text("CREATE INDEX work_items_assignee ON work_items (team_id, assignee_tenant_id)")
    )
    op.execute(
        sa.text(
            "CREATE INDEX work_items_decision ON work_items (decision_id) "
            "WHERE decision_id IS NOT NULL"
        )
    )

    # ---------------------------------------------------------------- comments
    #
    # `author_role_key` is a snapshot, for the same reason `signer_role_key` on
    # `decisions` is: roles change, and a comment read a year later should say
    # what the person was when they wrote it, not what they are now. Resolving
    # it live would quietly rewrite history every time someone is promoted.
    op.execute(
        sa.text(f"""
        CREATE TABLE decision_comments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            decision_id UUID NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
            parent_id UUID REFERENCES decision_comments(id) ON DELETE CASCADE,
            body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 4000),
            tier TEXT NOT NULL CHECK (tier IN {_TIERS}),
            kind TEXT NOT NULL DEFAULT 'comment' CHECK (kind IN ('comment','suggestion','question')),
            author_tenant_id UUID NOT NULL,
            author_role_key TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)
    )
    op.execute(
        sa.text(
            "CREATE INDEX decision_comments_thread ON decision_comments (decision_id, created_at)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX decision_comments_team ON decision_comments (team_id, created_at DESC)"
        )
    )

    # --------------------------------------------------------------------- RLS
    for table in ("work_items", "decision_comments"):
        op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                f"CREATE POLICY {table}_select ON {table} FOR SELECT TO mem_app USING ({_MEMBER})"
            )
        )
        op.execute(
            sa.text(
                f"CREATE POLICY {table}_insert ON {table} FOR INSERT TO mem_app "
                f"WITH CHECK ({_MEMBER})"
            )
        )

    # A work item moves; a comment does not. The absence of an UPDATE policy
    # and of the UPDATE grant below is what makes `decision_comments`
    # append-only, enforced by the database rather than by everyone
    # remembering. Same mechanism as `decisions` in 0046.
    op.execute(
        sa.text(
            "CREATE POLICY work_items_update ON work_items FOR UPDATE TO mem_app "
            f"USING ({_MEMBER}) WITH CHECK ({_MEMBER})"
        )
    )

    op.execute(sa.text("GRANT SELECT, INSERT, UPDATE ON work_items TO mem_app"))
    op.execute(sa.text("GRANT SELECT, INSERT ON decision_comments TO mem_app"))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS decision_comments"))
    op.execute(sa.text("DROP TABLE IF EXISTS work_items"))
