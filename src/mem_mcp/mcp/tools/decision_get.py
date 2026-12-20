"""decision_get: read one committed decision through the Hard Gate."""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from mem_mcp.db import tenant_tx
from mem_mcp.gate import read_decision
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import attach_people, not_found


class DecisionGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    decision_id: UUID


class DecisionGetOutput(BaseModel):
    decision: dict[str, Any]
    request_id: str


class DecisionGetTool(BaseTool):
    name: ClassVar[str] = "decision_get"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_get"]
    required_scope: ClassVar[str] = "memory.read"
    InputModel: ClassVar[type[BaseModel]] = DecisionGetInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionGetOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionGetInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            view = await read_decision(
                conn, tenant_id=ctx.tenant_id, team_id=inp.team_id, decision_id=inp.decision_id
            )
        if view is None:
            raise not_found("decision")
        await attach_people(ctx.db_pool, [view])
        return DecisionGetOutput(decision=view, request_id=ctx.request_id)
