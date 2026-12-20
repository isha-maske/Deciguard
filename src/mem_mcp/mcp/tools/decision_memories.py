"""decision_memories: the bridge between the governed store and the memory store.

Three reads in one tool, because they are three angles on the same question —
*where else does this sentence live, and is that wider than it should be?*

* `decision_id` — the memories a decision was built on.
* `memory_id` — the decisions that govern a memory, filtered to what you may
  read, and silent about what it removed.
* `scan_text` — team-visible memories that look like they restate a decision.
  A suggestion for a reviewer, not a verdict; signers only.
"""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mem_mcp.db import tenant_tx
from mem_mcp.gate import (
    read_decision_memories,
    read_memory_decisions,
    scan_memory_overlap,
)
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found


class DecisionMemoriesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    decision_id: UUID | None = Field(
        default=None, description="Memories this decision was built on"
    )
    memory_id: UUID | None = Field(default=None, description="Decisions that govern this memory")
    scan_text: str | None = Field(
        default=None,
        max_length=20_000,
        description=(
            "Text of a decision under review; returns team-visible memories that "
            "look like they restate it. Requires signing rights."
        ),
    )

    @model_validator(mode="after")
    def _exactly_one(self) -> DecisionMemoriesInput:
        given = [x for x in (self.decision_id, self.memory_id, self.scan_text) if x is not None]
        if len(given) != 1:
            raise ValueError("give exactly one of decision_id, memory_id or scan_text")
        return self


class DecisionMemoriesOutput(BaseModel):
    memories: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    suggestions: list[dict[str, Any]] = []
    request_id: str


class DecisionMemoriesTool(BaseTool):
    name: ClassVar[str] = "decision_memories"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_memories"]
    required_scope: ClassVar[str] = "memory.read"
    InputModel: ClassVar[type[BaseModel]] = DecisionMemoriesInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionMemoriesOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionMemoriesInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            if inp.decision_id is not None:
                rows = await read_decision_memories(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    decision_id=inp.decision_id,
                )
                if rows is None:
                    raise not_found("decision")
                return DecisionMemoriesOutput(memories=rows, request_id=ctx.request_id)

            if inp.memory_id is not None:
                rows = await read_memory_decisions(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    memory_id=inp.memory_id,
                )
                if rows is None:
                    raise not_found("project")
                return DecisionMemoriesOutput(decisions=rows, request_id=ctx.request_id)

            rows = await scan_memory_overlap(
                conn, tenant_id=ctx.tenant_id, team_id=inp.team_id, text=inp.scan_text or ""
            )
            if rows is None:
                # Not a signer, or not in the project. One answer for both, as
                # everywhere else: distinguishing them is itself a disclosure.
                raise not_found("project")
            return DecisionMemoriesOutput(suggestions=rows, request_id=ctx.request_id)
