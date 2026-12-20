"""Join decisions to memories, and notice when the join is a leak.

DeciGuard's claim is that every read of a decision passes through one
deterministic gate. The claim is true, and until this migration it was also
escapable, because a second store sits beside the first with different rules.

``memories`` has no tier. Its RLS policy is::

    tenant_id = current_tenant
    OR (visibility = 'team' AND team_id = ANY(current_user_active_team_ids()))

Membership, not role. A ``viewer`` and a ``customer`` are members, so a
team-visible memory is readable by every role in the project. Write "we're
cutting the admin console because Northwind's renewal is in March" as a
memory and it reaches the customer; write it as a ``restricted`` decision and
it does not. Same sentence, same agent, two stores, opposite outcomes.

That was survivable while nothing encouraged an agent to use both. Adding a
decision-capture skill alongside the existing memory-capture skill removes
that protection: the model now has two plausible places to put the same
sentence, and the ungoverned one is the easier call.

Three things here, in increasing order of how much they matter.

``decision_memories`` records which memories a decision was built on, so the
provenance runs all the way back — decision, to the turns it was extracted
from, to the memories that informed it.

``memory_ids`` on a candidate lets the proposer declare those links; like the
edges, they are created by the signature, never by the proposal.

``exposure_flag`` on ``decisions`` is the point of the exercise. When a
decision is signed at ``internal`` or ``restricted`` and a memory it is linked
to is team-visible, the governed record has an ungoverned copy, and the
signature records that fact. It is advisory — the third flag beside authority
and tier, and like them it never blocks, because a control that refuses at the
moment of need gets routed around. What it does is make the mismatch visible
to the person signing, while they can still do something about it.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0048_deciguard_memory_bridge"
down_revision = "0047_deciguard_capture_graph"
branch_labels = None
depends_on = None

_MEMBER = "can_access_team_resource(safe_current_tenant_id(), NULL::uuid, team_id)"

# 'informed_by' — this memory fed the decision.
# 'records'     — this memory states the decision; the decision is the governed
#                 version of it, and the memory is the loose copy. This is the
#                 kind that matters for exposure.
_LINK_KINDS = "('informed_by','records')"


def upgrade() -> None:
    op.execute(
        sa.text(f"""
        CREATE TABLE decision_memories (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            decision_id UUID NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
            memory_id UUID NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK (kind IN {_LINK_KINDS}),
            -- Snapshotted at signing, not read live. The question the flag
            -- answers is "was this decision signed while an ungoverned copy of
            -- it was visible to the whole team", and that is a fact about the
            -- moment of signing. A memory deleted or narrowed afterwards does
            -- not make the signature retrospectively fine.
            memory_visibility_at_link TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (decision_id, memory_id)
        )
        """)
    )
    op.execute(
        sa.text(
            "CREATE INDEX decision_memories_memory_idx "
            "ON decision_memories (team_id, memory_id)"
        )
    )

    op.execute(
        sa.text(
            "ALTER TABLE decision_candidates "
            "ADD COLUMN memory_ids JSONB NOT NULL DEFAULT '[]'::jsonb"
        )
    )

    # The third advisory flag. Same shape as authority_flag and tier_flag so
    # that anything already reading those needs no special case for this one.
    op.execute(
        sa.text("ALTER TABLE decisions ADD COLUMN exposure_flag BOOLEAN NOT NULL DEFAULT false")
    )
    op.execute(
        sa.text(
            "ALTER TABLE decisions ADD COLUMN exposure_detail JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
    )

    # Append-only, and the same revoke-then-grant as 0046 and 0047: production
    # runs ALTER DEFAULT PRIVILEGES granting UPDATE and DELETE on new tables.
    op.execute(sa.text("REVOKE ALL ON decision_memories FROM mem_app"))
    op.execute(sa.text("GRANT SELECT, INSERT ON decision_memories TO mem_app"))

    op.execute(sa.text("ALTER TABLE decision_memories ENABLE ROW LEVEL SECURITY"))
    op.execute(sa.text("ALTER TABLE decision_memories FORCE ROW LEVEL SECURITY"))
    op.execute(
        sa.text(
            "CREATE POLICY decision_memories_select ON decision_memories "
            f"FOR SELECT TO mem_app USING ({_MEMBER})"
        )
    )
    op.execute(
        sa.text(
            "CREATE POLICY decision_memories_insert ON decision_memories "
            f"FOR INSERT TO mem_app WITH CHECK ({_MEMBER})"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS decision_memories CASCADE"))
    op.execute(sa.text("ALTER TABLE decision_candidates DROP COLUMN IF EXISTS memory_ids"))
    op.execute(sa.text("ALTER TABLE decisions DROP COLUMN IF EXISTS exposure_detail"))
    op.execute(sa.text("ALTER TABLE decisions DROP COLUMN IF EXISTS exposure_flag"))
