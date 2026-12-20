"""decision_review: open a proposed draft for review, or reject it."""

from __future__ import annotations

from typing import Any, ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.db import tenant_tx
from mem_mcp.decisions import DecisionError, open_review, reject_candidate
from mem_mcp.gate import read_candidate
from mem_mcp.gate.tiers import Tier
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.errors import JsonRpcError
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found, to_rpc


class DecisionReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID
    action: Literal["open", "reject"] = "open"
    chosen_tier: Tier | None = None
    field_tiers: dict[str, Tier] | None = None
    reason: str = Field(default="", max_length=2000)


class DecisionReviewOutput(BaseModel):
    candidate: dict[str, Any]
    request_id: str


class DecisionReviewTool(BaseTool):
    name: ClassVar[str] = "decision_review"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_review"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = DecisionReviewInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionReviewOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionReviewInput)
        try:
            async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
                if inp.action == "reject":
                    if not inp.reason.strip():
                        raise JsonRpcError(
                            -32602,
                            "a reason is required to reject",
                            data={"errors": [{"path": "reason", "message": "required"}]},
                        )
                    await reject_candidate(
                        conn,
                        tenant_id=ctx.tenant_id,
                        candidate_id=inp.candidate_id,
                        reason=inp.reason,
                    )
                else:
                    await open_review(
                        conn,
                        tenant_id=ctx.tenant_id,
                        candidate_id=inp.candidate_id,
                        chosen_tier=inp.chosen_tier,
                        field_tiers=dict(inp.field_tiers) if inp.field_tiers is not None else None,
                    )
                view = await read_candidate(
                    conn, tenant_id=ctx.tenant_id, candidate_id=inp.candidate_id
                )
        except DecisionError as exc:
            raise to_rpc(exc) from exc
        if view is None:
            raise not_found("candidate")
        return DecisionReviewOutput(candidate=view, request_id=ctx.request_id)
