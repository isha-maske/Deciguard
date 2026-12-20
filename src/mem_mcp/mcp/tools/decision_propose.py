"""decision_propose: stage an unsigned draft decision (Capture proposes, never commits)."""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.db import tenant_tx
from mem_mcp.decisions import DecisionError, propose_candidate
from mem_mcp.gate.tiers import Tier
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import to_rpc


class EvidenceSpanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(
        min_length=1,
        max_length=2000,
        description=(
            "Verbatim substring of the turn, character for character. Not a paraphrase, "
            "not tidied up, no ellipses in place of omitted words — the server checks it "
            "against the retained turn and refuses anything that is not actually in it."
        ),
    )
    conversation_id: str = Field(min_length=1, max_length=200)
    turn_index: int = Field(ge=0)
    turn_hash: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="The hash conversation_ingest returned for this turn. Do not invent one.",
    )


class ProposedLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["DEPENDS_ON", "REFINES", "CONFLICTS_WITH", "IMPLEMENTS", "INFORMED_BY"]
    decision_id: UUID = Field(description="An already-committed decision in the same project")


class ProposedMemory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: UUID
    kind: Literal["informed_by", "records"] = Field(
        default="informed_by",
        description=(
            "informed_by: this memory fed the decision. records: this memory states "
            "the decision, so it is an ungoverned copy of it — say so, because a "
            "team-visible memory is readable by every role in the project."
        ),
    )


class DecisionProposeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    title: str = Field(min_length=1, max_length=300)
    choice: str = Field(min_length=1, max_length=20_000)
    reasoning: str = Field(default="", max_length=50_000)
    alternatives: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="Options that were genuinely on the table and were not taken",
    )
    constraints: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="What narrowed the choice: budget, deadline, policy, a prior commitment",
    )
    evidence: list[EvidenceSpanIn] = Field(min_length=1, max_length=50)
    tier: Tier = "internal"
    field_tiers: dict[str, Tier] = Field(default_factory=dict)
    blast_radius: int = Field(default=0, ge=0, le=1_000_000)
    supersedes_decision_id: UUID | None = None
    links: list[ProposedLink] = Field(
        default_factory=list,
        max_length=25,
        description=(
            "Edges to other decisions, created only when a human signs this one. "
            "Read left to right: this decision DEPENDS_ON that one."
        ),
    )
    memory_ids: list[ProposedMemory] = Field(
        default_factory=list,
        max_length=25,
        description=(
            "Memories this decision was built on, or that already state it. Cite any "
            "memory you wrote about this same decision: the signer needs to know the "
            "decision has an ungoverned copy before they choose its tier."
        ),
    )


class DecisionProposeOutput(BaseModel):
    candidate_id: UUID
    state: str
    expires_at: datetime
    evidence_verified: bool
    links_proposed: int
    memories_proposed: int
    request_id: str


class DecisionProposeTool(BaseTool):
    name: ClassVar[str] = "decision_propose"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_propose"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = DecisionProposeInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionProposeOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionProposeInput)
        try:
            async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
                made = await propose_candidate(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    title=inp.title,
                    choice=inp.choice,
                    reasoning=inp.reasoning,
                    alternatives=inp.alternatives,
                    constraints=inp.constraints,
                    evidence=[e.model_dump() for e in inp.evidence],
                    tier=inp.tier,
                    field_tiers=dict(inp.field_tiers),
                    blast_radius=inp.blast_radius,
                    supersedes_decision_id=inp.supersedes_decision_id,
                    links=[
                        {"kind": link.kind, "decision_id": str(link.decision_id)}
                        for link in inp.links
                    ],
                    memory_ids=[
                        {"kind": m.kind, "memory_id": str(m.memory_id)} for m in inp.memory_ids
                    ],
                )
        except DecisionError as exc:
            raise to_rpc(exc) from exc
        return DecisionProposeOutput(
            candidate_id=made["id"],
            state=made["state"],
            expires_at=made["expires_at"],
            evidence_verified=made["evidence_verified"],
            links_proposed=made["links_proposed"],
            memories_proposed=made["memories_proposed"],
            request_id=ctx.request_id,
        )
