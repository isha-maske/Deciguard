"""Write path of the decision workflow.

Capture proposes, a human signs, and the commit is one transaction.

* ``propose_candidate``  - stage an unsigned draft (needs team.propose_decision)
* ``open_review``        - a signer opens it (and may adjust the tier)
* ``reject_candidate``   - a signer rejects it
* ``sign_and_commit``    - signature + graph row + SUPERSEDE edge + ledger entry +
                           authority evaluation, all or nothing (invariant I4)

Callers pass a connection that is already inside ``tenant_tx``; the transaction
that tool opens IS the atomic unit, so any exception rolls everything back.

This module only WRITES the graph tables (INSERT ... decisions / edges /
ledger). Reads of the graph go through mem_mcp.gate (invariant I1).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.auth.permissions import ROLE_PERMISSIONS, Permission
from mem_mcp.auth.rbac import get_team_role
from mem_mcp.authority import evaluate_authority, get_authority, set_authority
from mem_mcp.capture.evidence import EvidenceError, EvidenceSpan
from mem_mcp.capture.transcript import verify_spans
from mem_mcp.decisions.constraints import project_constraints
from mem_mcp.decisions.links import (
    LinkError,
    commit_candidate_links,
    create_link,
    parse_links,
)
from mem_mcp.decisions.memories import (
    MemoryLinkError,
    evaluate_exposure,
    parse_memory_ids,
    resolve_memory_links,
    write_memory_links,
)
from mem_mcp.gate import SupersedeTargetError, ensure_supersedable, find_duplicate
from mem_mcp.gate.tiers import tier_rank, validate_field_tiers
from mem_mcp.memory.normalize import hash_content
from mem_mcp.workflow import DecisionState, InvalidTransitionError, ensure_transition

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]


class DecisionError(Exception):
    """Base class. ``code`` is a stable, machine-readable reason."""

    code = "decision_error"

    def __init__(self, message: str, **data: Any) -> None:
        super().__init__(message)
        self.message = message
        self.data = data


class NotFoundError(DecisionError):
    code = "not_found"


class PermissionDeniedError(DecisionError):
    code = "permission_denied"


class InvalidStateError(DecisionError):
    code = "invalid_state"


class ValidationFailedError(DecisionError):
    code = "validation_failed"


class DuplicateDecisionError(DecisionError):
    """An identical current decision exists: the caller is offered a merge instead."""

    code = "duplicate_decision"


class UnverifiedEvidenceError(DecisionError):
    """A span does not check out against the retained transcript.

    This is the refusal that gives P6 ("the AI is a productivity component, not
    a trust component") something to stand on. The model's job is to notice a
    decision and shape it; its quotations are checked by the server against
    what was actually said, and a quotation that is not in the retained turn is
    a fabrication whether or not the model meant it as one. ``verdicts`` says
    which spans failed and why, so the agent can correct itself rather than
    guess.
    """

    code = "unverified_evidence"


async def _require(
    conn: asyncpg.Connection, tenant_id: UUID, team_id: UUID, permission: Permission
) -> str:
    """Return the caller's role in the team, or raise.

    Not in the project -> NotFound (the project does not exist for you).
    In the project but the role lacks the permission -> PermissionDenied.
    """
    role = await get_team_role(conn, tenant_id, team_id)
    if role is None:
        raise NotFoundError("project not found")
    if permission not in ROLE_PERMISSIONS.get(role, set()):
        raise PermissionDeniedError(
            f"your role ({role}) lacks {permission.value}", missing_permission=permission.value
        )
    return role


async def propose_candidate(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    title: str,
    choice: str,
    reasoning: str,
    alternatives: list[str],
    constraints: list[str],
    evidence: list[dict[str, Any]],
    tier: str,
    field_tiers: dict[str, str],
    blast_radius: int,
    supersedes_decision_id: UUID | None,
    links: list[dict[str, Any]] | None = None,
    memory_ids: list[Any] | None = None,
    require_verified_evidence: bool = True,
) -> dict[str, Any]:
    role = await _require(conn, tenant_id, team_id, Permission.TEAM_PROPOSE_DECISION)
    try:
        spans = [EvidenceSpan(**e) for e in evidence]
        validate_field_tiers(tier, field_tiers)
    except (EvidenceError, TypeError, ValueError) as exc:
        raise ValidationFailedError(str(exc)) from exc
    if not spans:
        raise ValidationFailedError("at least one evidence span is required")

    # Evidence is checked against the retained transcript BEFORE anything is
    # staged (invariant I11). The alternative — accept now, verify at signing —
    # puts a human in front of quotations nobody has checked, which is the
    # precise failure this mechanism exists to prevent: a reviewer reading a
    # convincing paraphrase and signing it as a quotation.
    #
    # ``require_verified_evidence=False`` exists for the import path, where
    # historical decisions are loaded without their transcripts. Those
    # decisions are honest about being uncheckable; they do not get to pretend
    # otherwise by arriving through the same door.
    if require_verified_evidence:
        verdicts = await verify_spans(conn, team_id=team_id, spans=spans)
        bad = [v for v in verdicts if not v.ok]
        if bad:
            raise UnverifiedEvidenceError(
                "evidence does not match the retained transcript; "
                "ingest the conversation turns first, and quote them verbatim",
                verdicts=[v.as_dict() for v in verdicts],
            )

    try:
        parsed_links = parse_links(links or [])
        parsed_memories = parse_memory_ids(memory_ids or [])
    except (LinkError, MemoryLinkError) as exc:
        raise ValidationFailedError(str(exc)) from exc

    if supersedes_decision_id is not None:
        try:
            await ensure_supersedable(conn, team_id=team_id, decision_id=supersedes_decision_id)
        except SupersedeTargetError as exc:
            raise ValidationFailedError(str(exc)) from exc

    row = await conn.fetchrow(
        """
        INSERT INTO decision_candidates
            (team_id, state, title, alternatives, constraints, reasoning, choice, evidence,
             proposed_tier, field_tiers, blast_radius, supersedes_decision_id,
             proposer_tenant_id, proposer_kind, links, memory_ids)
        VALUES ($1, 'proposed', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14,
                $15)
        RETURNING id, state, expires_at
        """,
        team_id,
        title,
        alternatives,
        constraints,
        reasoning,
        choice,
        [s.as_dict() for s in spans],
        tier,
        field_tiers,
        blast_radius,
        supersedes_decision_id,
        tenant_id,
        "agent" if role == "service-bot" else "human",
        [{"kind": k, "decision_id": str(t)} for k, t in parsed_links],
        [{"kind": k, "memory_id": str(m)} for k, m in parsed_memories],
    )
    return {
        "id": row["id"],
        "state": row["state"],
        "expires_at": row["expires_at"],
        "evidence_verified": require_verified_evidence,
        "links_proposed": len(parsed_links),
        "memories_proposed": len(parsed_memories),
    }


async def _lock_candidate(conn: asyncpg.Connection, candidate_id: UUID) -> Any:
    row = await conn.fetchrow(
        "SELECT *, (expires_at <= now()) AS is_expired "
        "FROM decision_candidates WHERE id = $1 FOR UPDATE",
        candidate_id,
    )
    if row is None:
        raise NotFoundError("candidate not found")
    return row


def _move(state: str, to: DecisionState) -> None:
    try:
        ensure_transition(state, to)
    except InvalidTransitionError as exc:
        raise InvalidStateError(str(exc), state=state) from exc


async def open_review(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    candidate_id: UUID,
    chosen_tier: str | None = None,
    field_tiers: dict[str, str] | None = None,
) -> None:
    """proposed -> under_review. The reviewing human may adjust the tiers."""
    cand = await _lock_candidate(conn, candidate_id)
    await _require(conn, tenant_id, cand["team_id"], Permission.TEAM_SIGN_DECISION)
    if cand["is_expired"]:
        raise InvalidStateError("candidate has expired", state="expired")
    _move(cand["state"], DecisionState.UNDER_REVIEW)

    tier = chosen_tier or cand["chosen_tier"] or cand["proposed_tier"]
    tiers = field_tiers if field_tiers is not None else cand["field_tiers"]
    try:
        validate_field_tiers(tier, tiers)
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc
    await conn.execute(
        """
        UPDATE decision_candidates
        SET state = 'under_review', chosen_tier = $2, field_tiers = $3,
            reviewer_tenant_id = $4, updated_at = now()
        WHERE id = $1
        """,
        candidate_id,
        tier,
        tiers,
        tenant_id,
    )


async def reject_candidate(
    conn: asyncpg.Connection, *, tenant_id: UUID, candidate_id: UUID, reason: str
) -> None:
    cand = await _lock_candidate(conn, candidate_id)
    await _require(conn, tenant_id, cand["team_id"], Permission.TEAM_SIGN_DECISION)
    _move(cand["state"], DecisionState.REJECTED)
    await conn.execute(
        """
        UPDATE decision_candidates
        SET state = 'rejected', rejected_reason = $2, reviewer_tenant_id = $3, updated_at = now()
        WHERE id = $1
        """,
        candidate_id,
        reason,
        tenant_id,
    )


async def sign_and_commit(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    candidate_id: UUID,
    allow_duplicate: bool = False,
) -> dict[str, Any]:
    """under_review -> signed -> committed, atomically (I4).

    The caller's transaction wraps this whole function: the decision row, the
    SUPERSEDE edge, the ledger entry and the candidate's state change either all
    happen or none do. Authority and tier problems are recorded as advisory
    flags; they never block the signature.
    """
    cand = await _lock_candidate(conn, candidate_id)
    team_id: UUID = cand["team_id"]
    role = await _require(conn, tenant_id, team_id, Permission.TEAM_SIGN_DECISION)
    if cand["is_expired"]:
        raise InvalidStateError("candidate has expired", state="expired")
    _move(cand["state"], DecisionState.SIGNED)  # only under_review may be signed

    tier: str = cand["chosen_tier"] or cand["proposed_tier"]
    try:
        validate_field_tiers(tier, cand["field_tiers"])
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc

    content_hash = hash_content(f"{cand['title']}\n{cand['choice']}\n{cand['reasoning']}")
    supersedes: UUID | None = cand["supersedes_decision_id"]
    if supersedes is not None:
        try:
            await ensure_supersedable(conn, team_id=team_id, decision_id=supersedes)
        except SupersedeTargetError as exc:
            raise InvalidStateError(str(exc)) from exc
    elif not allow_duplicate:
        existing = await find_duplicate(conn, team_id=team_id, content_hash=content_hash)
        if existing is not None:
            raise DuplicateDecisionError(
                "an identical current decision already exists; supersede it or pass allow_duplicate",
                existing_decision_id=str(existing),
            )

    # Resolved before the INSERT because `decisions` is append-only: the
    # flag has to be on the row from the start, and the links cannot exist
    # until the row does.
    resolved_memories, _ = await resolve_memory_links(
        conn, team_id=team_id, raw_memory_ids=cand["memory_ids"]
    )
    exposure = evaluate_exposure(tier, [m for m in resolved_memories if m.get("linked")])

    signed_at: datetime = await conn.fetchval("SELECT now()")
    grant = await get_authority(conn, team_id=team_id, role_key=role, at=signed_at)
    verdict = evaluate_authority(cand["blast_radius"], grant)
    tier_flagged = tier_rank(tier) < tier_rank(cand["proposed_tier"])
    tier_detail = {"flagged": tier_flagged, "proposed": cand["proposed_tier"], "chosen": tier}

    decision_id: UUID = await conn.fetchval(
        """
        INSERT INTO decisions
            (team_id, candidate_id, title, alternatives, constraints, reasoning, choice,
             evidence, tier, field_tiers, blast_radius, authority_flag, authority_detail,
             tier_flag, tier_detail, exposure_flag, exposure_detail, content_hash,
             proposer_tenant_id, signed_by_tenant_id, signer_role_key, signed_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16,
                $17, $18, $19, $20, $21, $22)
        RETURNING id
        """,
        team_id,
        candidate_id,
        cand["title"],
        cand["alternatives"],
        cand["constraints"],
        cand["reasoning"],
        cand["choice"],
        cand["evidence"],
        tier,
        cand["field_tiers"],
        cand["blast_radius"],
        verdict.flagged,
        verdict.as_dict(),
        tier_flagged,
        tier_detail,
        exposure.flagged,
        exposure.as_dict(),
        content_hash,
        cand["proposer_tenant_id"],
        tenant_id,
        role,
        signed_at,
    )
    if supersedes is not None:
        await conn.execute(
            """
            INSERT INTO decision_edges (team_id, new_decision_id, old_decision_id, kind)
            VALUES ($1, $2, $3, 'SUPERSEDE')
            """,
            team_id,
            decision_id,
            supersedes,
        )

    # The edges the candidate proposed are created by the SIGNATURE, not by the
    # proposal: the human who signs the decision signs its edges with it, in
    # this same transaction. An agent never writes an edge.
    link_results = await commit_candidate_links(
        conn, team_id=team_id, decision_id=decision_id, raw_links=cand["links"]
    )

    await write_memory_links(
        conn, team_id=team_id, decision_id=decision_id, resolved=resolved_memories
    )

    # Constraints become nodes so they can be followed backwards: "what else
    # did this constraint shape?" is the question that gets asked when the
    # constraint changes, and a JSONB list on one row cannot answer it.
    constraint_ids = await project_constraints(
        conn,
        team_id=team_id,
        decision_id=decision_id,
        constraints=list(cand["constraints"] or []),
    )

    await conn.execute(
        """
        INSERT INTO decision_ledger (team_id, decision_id, event, actor_tenant_id, detail)
        VALUES ($1, $2, 'commit', $3, $4)
        """,
        team_id,
        decision_id,
        tenant_id,
        {
            "role": role,
            "authority": verdict.as_dict(),
            "tier": tier_detail,
            "supersedes": str(supersedes) if supersedes else None,
            # Skipped edges are recorded, not swallowed. An edge that could not
            # be created is a thing the reviewer believed about this decision
            # which turned out not to hold, and that belongs in the record.
            "links": link_results,
            "constraints": len(constraint_ids),
            "memories": resolved_memories,
            "exposure": exposure.as_dict(),
        },
    )
    await conn.execute(
        """
        UPDATE decision_candidates
        SET state = 'committed', decision_id = $2, reviewer_tenant_id = $3, updated_at = now()
        WHERE id = $1
        """,
        candidate_id,
        decision_id,
        tenant_id,
    )
    return {
        "decision_id": decision_id,
        "authority_flag": verdict.flagged,
        "authority_reason": verdict.reason,
        "tier_flag": tier_flagged,
        "signed_at": signed_at,
        "links": link_results,
        "constraint_ids": [str(c) for c in constraint_ids],
        "memories": resolved_memories,
        "exposure_flag": exposure.flagged,
        "exposure_reason": exposure.reason,
    }


async def add_link(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    subject_decision_id: UUID,
    object_decision_id: UUID,
    kind: str,
) -> dict[str, Any]:
    """Join two already-committed decisions. Signers only.

    The after-the-fact case: a dependency that nobody saw at signing time.
    It needs the signing permission for the same reason the edges inside a
    candidate do — a reviewer who trusts the graph stops reading at the edges,
    so an edge is an assertion of the same weight as the decisions it joins.
    """
    role = await _require(conn, tenant_id, team_id, Permission.TEAM_SIGN_DECISION)
    try:
        edge_id = await create_link(
            conn,
            team_id=team_id,
            subject_decision_id=subject_decision_id,
            object_decision_id=object_decision_id,
            kind=kind,
        )
    except LinkError as exc:
        raise ValidationFailedError(str(exc)) from exc
    await conn.execute(
        """
        INSERT INTO decision_ledger (team_id, decision_id, event, actor_tenant_id, detail)
        VALUES ($1, $2, 'link', $3, $4)
        """,
        team_id,
        subject_decision_id,
        tenant_id,
        {
            "role": role,
            "kind": kind,
            "object_decision_id": str(object_decision_id),
            "created": edge_id is not None,
        },
    )
    return {"edge_id": str(edge_id) if edge_id else None, "created": edge_id is not None}


async def set_authority_grant(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    role_key: str,
    max_blast_radius: int,
    valid_from: datetime,
) -> UUID:
    await _require(conn, tenant_id, team_id, Permission.TEAM_MANAGE_AUTHORITY)
    try:
        return await set_authority(
            conn,
            team_id=team_id,
            role_key=role_key,
            max_blast_radius=max_blast_radius,
            valid_from=valid_from,
            actor_tenant_id=tenant_id,
        )
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc


async def set_project_status(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    completed: bool,
    summary: str,
    open_items: list[str],
) -> None:
    await _require(conn, tenant_id, team_id, Permission.TEAM_MANAGE_SETTINGS)
    await conn.execute(
        """
        INSERT INTO project_status (team_id, completed, summary, open_items, updated_by_tenant_id)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (team_id) DO UPDATE
            SET completed = EXCLUDED.completed, summary = EXCLUDED.summary,
                open_items = EXCLUDED.open_items,
                updated_by_tenant_id = EXCLUDED.updated_by_tenant_id, updated_at = now()
        """,
        team_id,
        completed,
        summary,
        open_items,
        tenant_id,
    )
