"""decision_list: list committed decisions through the Hard Gate."""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.db import tenant_tx
from mem_mcp.gate import list_decisions
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import attach_people, not_found


class DecisionListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    limit: int = Field(default=50, ge=1, le=200)
    include_superseded: bool = False


class DecisionListOutput(BaseModel):
    decisions: list[dict[str, Any]]
    request_id: str


class DecisionListTool(BaseTool):
    name: ClassVar[str] = "decision_list"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_list"]
    required_scope: ClassVar[str] = "memory.read"
    InputModel: ClassVar[type[BaseModel]] = DecisionListInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionListOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionListInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            views = await list_decisions(
                conn,
                tenant_id=ctx.tenant_id,
                team_id=inp.team_id,
                limit=inp.limit,
                include_superseded=inp.include_superseded,
            )
        if views is None:
            raise not_found("project")
        await attach_people(ctx.db_pool, views)
        return DecisionListOutput(decisions=views, request_id=ctx.request_id)
