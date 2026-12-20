"""Edges between decisions: who may assert one, and what an assertion must survive.

An edge is a claim about two signed records — "this decision depends on that
one", "this one conflicts with that one" — and a claim of that kind is exactly
as consequential as the decisions it joins. A reviewer who trusts the graph
will stop reading at the edges. So edges live under the same rule as decisions:
**an agent may propose one, only a human signature creates one.**

There are two ways in, and they are the same way underneath:

* a candidate carries ``links``, and ``sign_and_commit`` writes them in the
  transaction that creates the decision — so the human who signs the decision
  signs its edges with it;
* a signer adds an edge between two decisions that are already committed,
  which is the after-the-fact case (a dependency nobody noticed at the time).

Both land in :func:`create_link`, which is the only writer of
``decision_edges`` other than the ``SUPERSEDE`` edge that
``sign_and_commit`` writes directly.

SUPERSEDE is deliberately *not* available here. It is not an annotation; it
retires a decision, and it has its own path through ``supersedes_decision_id``
with its own duplicate and supersedability checks. Letting it in through the
side door would mean a decision could be retired without any of them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from mem_mcp.gate import decisions_exist_in_team, edge_would_cycle

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

# Read left to right: subject KIND object. "D depends on E", "D refines E".
LINK_KINDS: Final[tuple[str, ...]] = (
    "DEPENDS_ON",
    "REFINES",
    "CONFLICTS_WITH",
    "IMPLEMENTS",
    "INFORMED_BY",
)

# Kinds that must stay acyclic. A decision cannot, through any chain, depend on
# or refine itself: that is not a strange graph, it is a modelling error, and it
# makes the graph view unorderable. CONFLICTS_WITH is symmetric by nature and
# INFORMED_BY is a provenance note, so neither is constrained.
ACYCLIC_KINDS: Final[frozenset[str]] = frozenset({"DEPENDS_ON", "REFINES", "IMPLEMENTS"})

MAX_LINKS_PER_CANDIDATE: Final[int] = 25


class LinkError(ValueError):
    """An edge cannot be created."""


def parse_links(raw: Any) -> list[tuple[str, UUID]]:
    """Validate a candidate's ``links`` payload into (kind, target) pairs."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LinkError("links must be a list")
    if len(raw) > MAX_LINKS_PER_CANDIDATE:
        raise LinkError(f"at most {MAX_LINKS_PER_CANDIDATE} links per decision")
    out: list[tuple[str, UUID]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise LinkError("each link must be an object with 'kind' and 'decision_id'")
        kind = item.get("kind")
        target = item.get("decision_id")
        if kind not in LINK_KINDS:
            raise LinkError(f"unknown link kind {kind!r}; expected one of {', '.join(LINK_KINDS)}")
        try:
            target_id = target if isinstance(target, UUID) else UUID(str(target))
        except (TypeError, ValueError) as exc:
            raise LinkError(f"link decision_id {target!r} is not a UUID") from exc
        out.append((str(kind), target_id))
    # Two identical edges are one edge; the unique index would refuse the second
    # anyway, and failing the whole signature over a duplicated hint is worse
    # than quietly collapsing it.
    return list(dict.fromkeys(out))


async def _would_create_cycle(
    conn: asyncpg.Connection, *, team_id: UUID, subject: UUID, obj: UUID, kind: str
) -> bool:
    """Whether this edge closes a loop — policy here, the traversal in the gate.

    Which kinds must stay acyclic is a decision about what the graph means, so
    it belongs to the write path. Reading ``decision_edges`` to find out is a
    read of the graph, so it belongs to the gate (invariant I1). The early
    return also keeps the common case free: a CONFLICTS_WITH edge never
    touches the database for this.
    """
    if kind not in ACYCLIC_KINDS:
        return False
    return await edge_would_cycle(conn, team_id=team_id, subject=subject, obj=obj, kind=kind)


async def create_link(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    subject_decision_id: UUID,
    object_decision_id: UUID,
    kind: str,
) -> UUID | None:
    """Write one edge. Returns its id, or None when the edge already existed.

    The caller is responsible for having checked that the actor may sign in
    this team; this function enforces only what is true of every edge.
    """
    if kind not in LINK_KINDS:
        raise LinkError(f"unknown link kind {kind!r}")
    if subject_decision_id == object_decision_id:
        raise LinkError("a decision cannot link to itself")

    # Both endpoints must be committed decisions of THIS project. Without this
    # an edge could name a decision in another team, and the gate would then be
    # asked to decide the visibility of a row it cannot see at all.
    if not await decisions_exist_in_team(
        conn, team_id=team_id, decision_ids=[subject_decision_id, object_decision_id]
    ):
        raise LinkError("both decisions must exist in this project")

    if await _would_create_cycle(
        conn, team_id=team_id, subject=subject_decision_id, obj=object_decision_id, kind=kind
    ):
        raise LinkError(f"that {kind} edge would create a cycle")

    return await conn.fetchval(  # type: ignore[no-any-return]
        """
        INSERT INTO decision_edges (team_id, new_decision_id, old_decision_id, kind)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (new_decision_id, old_decision_id, kind) DO NOTHING
        RETURNING id
        """,
        team_id,
        subject_decision_id,
        object_decision_id,
        kind,
    )


async def commit_candidate_links(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    decision_id: UUID,
    raw_links: Any,
) -> list[dict[str, Any]]:
    """Create the edges a candidate proposed, inside the signing transaction.

    A proposed edge that cannot be created — the target was superseded away, or
    somebody signed a decision that closes a cycle — is recorded as skipped
    rather than raising. The decision itself is the thing being signed; losing
    it because an advisory edge no longer fits would be the tail wagging the
    dog, and the skip is written into the ledger where a reviewer will see it.
    """
    results: list[dict[str, Any]] = []
    for kind, target in parse_links(raw_links):
        try:
            edge_id = await create_link(
                conn,
                team_id=team_id,
                subject_decision_id=decision_id,
                object_decision_id=target,
                kind=kind,
            )
        except LinkError as exc:
            results.append(
                {"kind": kind, "decision_id": str(target), "created": False, "skipped": str(exc)}
            )
            continue
        results.append(
            {
                "kind": kind,
                "decision_id": str(target),
                "created": edge_id is not None,
                "skipped": None if edge_id is not None else "edge already exists",
            }
        )
    return results
