"""project_status_set: record whether a project is completed (owner/admin only)."""

from __future__ import annotations

from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.db import tenant_tx
from mem_mcp.decisions import DecisionError, set_project_status
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import to_rpc


class ProjectStatusSetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    completed: bool
    summary: str = Field(default="", max_length=20_000)
    open_items: list[str] = Field(default_factory=list, max_length=200)


class ProjectStatusSetOutput(BaseModel):
    team_id: UUID
    completed: bool
    request_id: str


class ProjectStatusSetTool(BaseTool):
    name: ClassVar[str] = "project_status_set"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["project_status_set"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = ProjectStatusSetInput
    OutputModel: ClassVar[type[BaseModel]] = ProjectStatusSetOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, ProjectStatusSetInput)
        try:
            async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
                await set_project_status(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    completed=inp.completed,
                    summary=inp.summary,
                    open_items=inp.open_items,
                )
        except DecisionError as exc:
            raise to_rpc(exc) from exc
        return ProjectStatusSetOutput(
            team_id=inp.team_id, completed=inp.completed, request_id=ctx.request_id
        )
