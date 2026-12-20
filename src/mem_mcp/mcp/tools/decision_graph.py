"""decision_graph: read the decision graph through the Hard Gate.

Three reads over one gate-filtered view: the whole project, the neighbourhood
of one decision, or everything a constraint shaped. All three obey invariant
I12 — an edge exists for you only when both of its endpoints do.
"""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mem_mcp.db import tenant_tx
from mem_mcp.gate import read_constraint_impact, read_graph, read_neighbourhood
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import attach_people, not_found


class DecisionGraphInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    decision_id: UUID | None = Field(
        default=None, description="Centre the graph on one decision instead of the whole project"
    )
    constraint_id: UUID | None = Field(
        default=None, description="Return every decision this constraint shaped"
    )
    depth: int = Field(default=1, ge=1, le=4)
    limit: int = Field(default=200, ge=1, le=500)
    include_constraints: bool = True

    @model_validator(mode="after")
    def _one_focus(self) -> DecisionGraphInput:
        if self.decision_id is not None and self.constraint_id is not None:
            raise ValueError("give decision_id or constraint_id, not both")
        return self


class DecisionGraphOutput(BaseModel):
    graph: dict[str, Any]
    request_id: str


class DecisionGraphTool(BaseTool):
    name: ClassVar[str] = "decision_graph"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_graph"]
    required_scope: ClassVar[str] = "memory.read"
    InputModel: ClassVar[type[BaseModel]] = DecisionGraphInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionGraphOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionGraphInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            if inp.constraint_id is not None:
                view = await read_constraint_impact(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    constraint_id=inp.constraint_id,
                )
                missing = "constraint"
            elif inp.decision_id is not None:
                view = await read_neighbourhood(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    decision_id=inp.decision_id,
                    depth=inp.depth,
                )
                missing = "decision"
            else:
                view = await read_graph(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    limit=inp.limit,
                    include_constraints=inp.include_constraints,
                )
                missing = "project"
        if view is None:
            raise not_found(missing)
        await attach_people(ctx.db_pool, view.get("nodes", []))
        return DecisionGraphOutput(graph=view, request_id=ctx.request_id)
