"""conversation_ingest: retain verbatim turns and get back their hashes.

The tool that makes capture from a live chat possible at all. ``decision_propose``
wants a SHA-256 per evidence span and the caller is a language model, which
cannot compute one — so the model sends the text and the server returns the
hash. The retained turn is also what every later verification checks against.
"""

from __future__ import annotations

from typing import ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp.auth.permissions import ROLE_PERMISSIONS, Permission
from mem_mcp.auth.rbac import get_team_role
from mem_mcp.capture.transcript import TranscriptError, TurnIn, ingest
from mem_mcp.db import tenant_tx
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.errors import JsonRpcError
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found


class TurnPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turn_index: int = Field(ge=0, description="0-based position of this turn in the conversation")
    speaker: Literal["user", "assistant", "system", "tool"]
    text: str = Field(min_length=1, max_length=200_000, description="The turn, verbatim")


class ConversationIngestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    conversation_id: str = Field(min_length=1, max_length=200)
    turns: list[TurnPayload] = Field(min_length=1, max_length=100)


class IngestedTurn(BaseModel):
    turn_index: int
    turn_hash: str
    created: bool


class ConversationIngestOutput(BaseModel):
    conversation_id: str
    turns: list[IngestedTurn]
    request_id: str


class ConversationIngestTool(BaseTool):
    name: ClassVar[str] = "conversation_ingest"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["conversation_ingest"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = ConversationIngestInput
    OutputModel: ClassVar[type[BaseModel]] = ConversationIngestOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, ConversationIngestInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            # Retaining a transcript is proposing evidence, so it sits behind
            # the propose permission — the same gate the candidate itself will
            # pass through. A role that may not propose has no business
            # writing turns that a proposal would later lean on.
            role = await get_team_role(conn, ctx.tenant_id, inp.team_id)
            if role is None:
                raise not_found("project")
            if Permission.TEAM_PROPOSE_DECISION not in ROLE_PERMISSIONS.get(role, set()):
                raise JsonRpcError(
                    -32000,
                    f"your role ({role}) may not propose decisions",
                    data={
                        "code": "permission_denied",
                        "missing_permission": Permission.TEAM_PROPOSE_DECISION.value,
                    },
                )
            try:
                results = await ingest(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    conversation_id=inp.conversation_id,
                    turns=[
                        TurnIn(turn_index=t.turn_index, speaker=t.speaker, text=t.text)
                        for t in inp.turns
                    ],
                )
            except TranscriptError as exc:
                raise JsonRpcError(-32602, str(exc), data={"code": "transcript_rejected"}) from exc
        return ConversationIngestOutput(
            conversation_id=inp.conversation_id,
            turns=[IngestedTurn(**r) for r in results],
            request_id=ctx.request_id,
        )
