"""decision_comments: read a decision's thread, or add to it.

One tool rather than two. Reading a thread and replying to it are the same
act from the caller's side, and splitting them would mean an agent could
reply without having read what it is replying to — which is exactly the
failure mode where a model answers a question nobody asked at a tier nobody
chose.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mem_mcp import directory
from mem_mcp.db import tenant_tx
from mem_mcp.gate import read_comments, read_recent_comments
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.errors import JsonRpcError
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found
from mem_mcp.work import NotPermittedError, add_comment
from mem_mcp.work.service import NotFoundError


class DecisionCommentsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    #: Omit for the project-wide feed: the latest discussion across every
    #: decision you can see. Required to add a comment, because a comment
    #: without a decision is a note in a vacuum.
    decision_id: UUID | None = None
    body: str | None = Field(default=None, max_length=4000)
    limit: int = Field(default=20, ge=1, le=100)
    tier: Literal["client", "internal", "restricted"] = "client"
    kind: Literal["comment", "suggestion", "question"] = "comment"
    parent_id: UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> DecisionCommentsInput:
        if self.parent_id is not None and not self.body:
            raise ValueError("parent_id is only meaningful when adding a comment")
        if self.body and self.decision_id is None:
            raise ValueError("decision_id is required when adding a comment")
        return self


class DecisionCommentsOutput(BaseModel):
    decision_id: str | None
    comments: list[dict[str, Any]]
    added: dict[str, Any] | None = None
    request_id: str


class DecisionCommentsTool(BaseTool):
    name: ClassVar[str] = "decision_comments"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["decision_comments"]
    # memory.write, not memory.read: this tool can add a comment. A read-only
    # token asking for the thread would be a reasonable thing to allow, but
    # not through an input shape where one extra field turns it into a write.
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = DecisionCommentsInput
    OutputModel: ClassVar[type[BaseModel]] = DecisionCommentsOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, DecisionCommentsInput)
        added: dict[str, Any] | None = None
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            if inp.body and inp.decision_id is not None:
                try:
                    added = await add_comment(
                        conn,
                        tenant_id=ctx.tenant_id,
                        team_id=inp.team_id,
                        decision_id=inp.decision_id,
                        body=inp.body,
                        tier=inp.tier,
                        kind=inp.kind,
                        parent_id=inp.parent_id,
                    )
                except NotPermittedError as exc:
                    raise JsonRpcError(
                        -32000, str(exc), data={"code": "permission_denied"}
                    ) from exc
                except NotFoundError as exc:
                    raise not_found(str(exc)) from exc
                except ValueError as exc:
                    raise JsonRpcError(
                        -32602, str(exc), data={"code": "validation_failed"}
                    ) from exc

            thread = (
                await read_comments(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    decision_id=inp.decision_id,
                )
                if inp.decision_id is not None
                else await read_recent_comments(
                    conn,
                    tenant_id=ctx.tenant_id,
                    team_id=inp.team_id,
                    limit=inp.limit,
                )
            )
        if thread is None:
            raise not_found("project")

        names = await directory.resolve(ctx.db_pool, [c["author"] for c in thread])
        for comment in thread:
            comment["author_name"] = names.get(comment["author"], {}).get("name")

        return DecisionCommentsOutput(
            decision_id=str(inp.decision_id) if inp.decision_id else None,
            comments=thread,
            added=added,
            request_id=ctx.request_id,
        )
