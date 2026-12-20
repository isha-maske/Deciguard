"""project_status_get: 'is the project completed?' answered through the Hard Gate."""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from mem_mcp.db import tenant_tx
from mem_mcp.gate import read_project_status
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found


class ProjectStatusGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID


class ProjectStatusGetOutput(BaseModel):
    status: dict[str, Any]
    request_id: str


class ProjectStatusGetTool(BaseTool):
    name: ClassVar[str] = "project_status_get"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["project_status_get"]
    required_scope: ClassVar[str] = "memory.read"
    InputModel: ClassVar[type[BaseModel]] = ProjectStatusGetInput
    OutputModel: ClassVar[type[BaseModel]] = ProjectStatusGetOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, ProjectStatusGetInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            view = await read_project_status(conn, tenant_id=ctx.tenant_id, team_id=inp.team_id)
        if view is None:
            raise not_found("project")
        return ProjectStatusGetOutput(status=view, request_id=ctx.request_id)
