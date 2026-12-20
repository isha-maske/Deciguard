"""The bridge between the governed store and the ungoverned one.

Two stores hold the same kind of sentence under different rules. ``decisions``
has tiers and a gate; ``memories`` has team membership and nothing else, so a
``viewer`` and a ``customer`` read every team-visible memory. The governance
layer's leakage result is a statement about the first store, and an agent with
access to both can make it irrelevant by writing to the second.

This module does not try to fix the memory store. Adding a tier column to the
sponsor's core table would be a large, invasive change to something the rest of
the system depends on, and it would still not cover the memories already
written. What it does instead is make the overlap *visible*:

* ``link_memories`` records which memories a decision was built on, so the
  provenance chain runs decision -> retained turns -> memories.
* ``evaluate_exposure`` asks one question at signing: is this decision
  narrower than a memory that states it? If so the signature carries a flag.

The flag is advisory, like authority and tier. Blocking would be the wrong
move twice over: the memory already exists, so refusing the signature removes
the governed record and leaves the ungoverned one standing — strictly worse
than signing with a flag on it. What a reviewer needs is to know, in the
second before they sign, that the thing they are about to mark `restricted`
is already readable by the client.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.gate import memory_visibility
from mem_mcp.gate.tiers import tier_rank

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

LINK_KINDS: tuple[str, ...] = ("informed_by", "records")
MAX_MEMORY_LINKS = 25

# A memory with this visibility is readable by every member of the team,
# whatever their role — which is exactly what 'client' means on the decision
# side. So a team-visible memory is equivalent to a client-tier decision, and
# anything stricter than that is a mismatch worth recording.
TEAM_WIDE = "team"
EQUIVALENT_TIER = "client"


class MemoryLinkError(ValueError):
    """A memory cannot be linked to a decision."""


@dataclass(frozen=True)
class ExposureVerdict:
    """Whether a decision is narrower than a memory that states it."""

    flagged: bool
    reason: str
    memories: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {"flagged": self.flagged, "reason": self.reason, "memories": self.memories}


def parse_memory_ids(raw: Any) -> list[tuple[str, UUID]]:
    """Validate a candidate's ``memory_ids`` payload into (kind, memory) pairs.

    Accepts a bare id as shorthand for ``informed_by``, because that is what an
    agent naturally sends when it is citing a memory rather than making a claim
    about the relationship.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise MemoryLinkError("memory_ids must be a list")
    if len(raw) > MAX_MEMORY_LINKS:
        raise MemoryLinkError(f"at most {MAX_MEMORY_LINKS} memory links per decision")
    out: list[tuple[str, UUID]] = []
    for item in raw:
        if isinstance(item, dict):
            kind = item.get("kind", "informed_by")
            value = item.get("memory_id")
        else:
            kind, value = "informed_by", item
        if kind not in LINK_KINDS:
            raise MemoryLinkError(
                f"unknown memory link kind {kind!r}; expected one of {', '.join(LINK_KINDS)}"
            )
        try:
            memory_id = value if isinstance(value, UUID) else UUID(str(value))
        except (TypeError, ValueError) as exc:
            raise MemoryLinkError(f"memory_id {value!r} is not a UUID") from exc
        out.append((str(kind), memory_id))
    return list(dict.fromkeys(out))


def evaluate_exposure(tier: str, linked: list[dict[str, Any]]) -> ExposureVerdict:
    """Is this decision narrower than a memory that states it?

    Pure, so the reviewer can be shown the same verdict before signing that the
    ledger will record after. Only ``records`` links count: a memory that
    merely *informed* a decision is a different sentence and may legitimately
    be wider. A memory that *states* the decision is a copy of it.
    """
    if tier_rank(tier) <= tier_rank(EQUIVALENT_TIER):
        return ExposureVerdict(False, "decision is client-visible; no memory can be wider", [])

    wider = [m for m in linked if m.get("kind") == "records" and m.get("visibility") == TEAM_WIDE]
    if not wider:
        return ExposureVerdict(False, "no team-visible memory states this decision", [])
    return ExposureVerdict(
        True,
        (
            f"this decision is {tier}, but {len(wider)} memory/memories stating it are "
            f"visible to every member of the project, including roles that may not read "
            f"the decision itself"
        ),
        wider,
    )


async def resolve_memory_links(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    raw_memory_ids: Any,
) -> tuple[list[dict[str, Any]], ExposureVerdict]:
    """Look the memories up and judge the result, writing nothing.

    Split from the write because ``decisions`` is append-only: the exposure
    flag has to be known before the row is inserted, and the links cannot be
    inserted until the row exists. Trying to do both at once would mean either
    an UPDATE the privileges forbid, or a flag computed from links written
    after the decision it describes.

    Separating them is also what lets the review screen show the signer the
    same verdict the ledger will record, before they commit to it. A warning
    that only appears afterwards is an audit trail, not a control.
    """
    pairs = parse_memory_ids(raw_memory_ids)
    if not pairs:
        return [], evaluate_exposure("client", [])

    found = await memory_visibility(conn, team_id=team_id, memory_ids=[m for _, m in pairs])

    results: list[dict[str, Any]] = []
    for kind, memory_id in pairs:
        visibility = found.get(memory_id)
        if visibility is None:
            # Deleted since the proposal, or never in this project. Recorded
            # rather than raised: losing the decision over a broken provenance
            # pointer would be the tail wagging the dog, and the skip goes into
            # the ledger where a reviewer will see it.
            results.append(
                {
                    "memory_id": str(memory_id),
                    "kind": kind,
                    "linked": False,
                    "skipped": "memory not found in this project",
                }
            )
            continue
        results.append(
            {
                "memory_id": str(memory_id),
                "kind": kind,
                "visibility": visibility,
                "linked": True,
                "skipped": None,
            }
        )
    return results, ExposureVerdict(False, "", [])


async def write_memory_links(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    decision_id: UUID,
    resolved: list[dict[str, Any]],
) -> None:
    """Persist the links that resolved, inside the signing transaction (I4)."""
    for item in resolved:
        if not item.get("linked"):
            continue
        await conn.execute(
            """
            INSERT INTO decision_memories
                (team_id, decision_id, memory_id, kind, memory_visibility_at_link)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (decision_id, memory_id) DO NOTHING
            """,
            team_id,
            decision_id,
            UUID(item["memory_id"]),
            item["kind"],
            item["visibility"],
        )
