"""decision_link: join two committed decisions. Signers only.

An edge is an assertion about two signed records, so it is written by the same
people who may sign them. An agent that notices a dependency puts it in the
``links`` of a proposal and lets the human signature create it.
"""

from __future__ import annotations

from typing import ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.db import tenant_tx
from mem_mcp.decisions import DecisionError, add_link
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import to_rpc

LinkKind = Literal["DEPENDS_ON", "REFINES", "CONFLICTS_WITH", "IMPLEMENTS", "INFORMED_BY"]


class DecisionLinkInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    decision_id: UUID = Field(description="The subject: the decision the edge starts from")
    related_decision_id: UUID = Field(description="The object: the decision it points at")
    kind: LinkKind = Field(
        description="Read left to right: <decision_id> DEPENDS_ON <related_decision_id>"
    )


class DecisionLinkOutput(BaseModel):
    edge_id: str | None
    created: bool
    request_id: str


class DecisionLinkTool(BaseTool):
    name: ClassVar[str] = "decision_link"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_link"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = DecisionLinkInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionLinkOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionLinkInput)
        try:
            async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
                made = await add_link(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    subject_decision_id=inp.decision_id,
                    object_decision_id=inp.related_decision_id,
                    kind=inp.kind,
                )
        except DecisionError as exc:
            raise to_rpc(exc) from exc
        return DecisionLinkOutput(
            edge_id=made["edge_id"], created=made["created"], request_id=ctx.request_id
        )
