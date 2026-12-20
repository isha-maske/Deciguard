"""decision_queue: the drafts waiting for a human.

Capture proposes and stops. Without a queue the proposal sits in a table
nobody looks at, and "a human signs it" is a sentence in the architecture
rather than a thing that happens.
"""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.db import tenant_tx
from mem_mcp.gate import list_candidates
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found


class DecisionQueueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    states: list[str] | None = Field(
        default=None,
        description="Default: proposed and under_review — the ones awaiting a human",
    )
    limit: int = Field(default=50, ge=1, le=200)


class DecisionQueueOutput(BaseModel):
    candidates: list[dict[str, Any]]
    # Whether the caller may sign. Decided by the gate and carried here so no
    # client has to re-derive it from a role name.
    viewer_may_sign: bool
    role: str
    request_id: str


class DecisionQueueTool(BaseTool):
    name: ClassVar[str] = "decision_queue"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_queue"]
    required_scope: ClassVar[str] = "memory.read"
    InputModel: ClassVar[type[BaseModel]] = DecisionQueueInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionQueueOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionQueueInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            rows = await list_candidates(
                conn,
                tenant_id=ctx.tenant_id,
                team_id=inp.team_id,
                states=inp.states,
                limit=inp.limit,
            )
        if rows is None:
            raise not_found("project")
        return DecisionQueueOutput(
            candidates=rows["candidates"],
            viewer_may_sign=rows["viewer_may_sign"],
            role=rows["role"],
            request_id=ctx.request_id,
        )
