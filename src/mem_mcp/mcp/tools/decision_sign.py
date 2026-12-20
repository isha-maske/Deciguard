"""decision_sign: sign a draft under review. One transaction: all or nothing."""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from mem_mcp.db import tenant_tx
from mem_mcp.decisions import DecisionError, sign_and_commit
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import to_rpc


class DecisionSignInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID
    allow_duplicate: bool = False


class DecisionSignOutput(BaseModel):
    decision_id: UUID
    state: str
    signed_at: datetime
    authority_flag: bool
    authority_reason: str
    tier_flag: bool
    # What the signature created besides the decision row: the edges the
    # candidate proposed, and the constraint nodes it was projected into.
    # A skipped edge is reported, not swallowed -- the reviewer believed
    # something about this decision that turned out not to hold.
    links: list[dict[str, Any]] = []
    constraint_ids: list[str] = []
    memories: list[dict[str, Any]] = []
    # True when a memory visible to the whole project states this decision
    # even though the decision itself is internal or restricted. Advisory,
    # like the other two flags, and recorded on the signed row.
    exposure_flag: bool = False
    exposure_reason: str = ""
    request_id: str


class DecisionSignTool(BaseTool):
    name: ClassVar[str] = "decision_sign"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_sign"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = DecisionSignInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionSignOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionSignInput)
        try:
            # The transaction opened here is the atomic unit of the commit (I4).
            async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
                done = await sign_and_commit(
                    conn,
                    tenant_id=ctx.tenant_id,
                    candidate_id=inp.candidate_id,
                    allow_duplicate=inp.allow_duplicate,
                )
        except DecisionError as exc:
            raise to_rpc(exc) from exc
        return DecisionSignOutput(
            decision_id=done["decision_id"],
            state="committed",
            signed_at=done["signed_at"],
            authority_flag=done["authority_flag"],
            authority_reason=done["authority_reason"],
            tier_flag=done["tier_flag"],
            links=done.get("links", []),
            constraint_ids=done.get("constraint_ids", []),
            memories=done.get("memories", []),
            exposure_flag=done.get("exposure_flag", False),
            exposure_reason=done.get("exposure_reason", ""),
            request_id=ctx.request_id,
        )
