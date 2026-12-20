"""authority_set: set a role's maximum blast radius in a project, from a given time."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.db import tenant_tx
from mem_mcp.decisions import DecisionError, set_authority_grant
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import to_rpc


class AuthoritySetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    role_key: str = Field(min_length=1, max_length=64)
    max_blast_radius: int = Field(ge=0, le=1_000_000)
    valid_from: datetime | None = None  # default: now


class AuthoritySetOutput(BaseModel):
    grant_id: UUID
    role_key: str
    max_blast_radius: int
    valid_from: datetime
    request_id: str


class AuthoritySetTool(BaseTool):
    name: ClassVar[str] = "authority_set"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["authority_set"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = AuthoritySetInput
    OutputModel: ClassVar[type[BaseModel]] = AuthoritySetOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, AuthoritySetInput)
        valid_from = inp.valid_from or datetime.now(UTC)
        if valid_from.tzinfo is None:
            valid_from = valid_from.replace(tzinfo=UTC)
        try:
            async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
                grant_id = await set_authority_grant(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    role_key=inp.role_key,
                    max_blast_radius=inp.max_blast_radius,
                    valid_from=valid_from,
                )
        except DecisionError as exc:
            raise to_rpc(exc) from exc
        return AuthoritySetOutput(
            grant_id=grant_id,
            role_key=inp.role_key,
            max_blast_radius=inp.max_blast_radius,
            valid_from=valid_from,
            request_id=ctx.request_id,
        )
