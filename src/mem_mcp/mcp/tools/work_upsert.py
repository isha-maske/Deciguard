"""work_upsert: create a task, or move one that already exists."""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mem_mcp.db import tenant_tx
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.errors import JsonRpcError
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found
from mem_mcp.work import NotPermittedError, create_work_item, update_work_item
from mem_mcp.work.service import NotFoundError


class WorkUpsertInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    item_id: UUID | None = None
    title: str | None = Field(default=None, max_length=300)
    detail: str | None = Field(default=None, max_length=4000)
    decision_id: UUID | None = None
    assignee_tenant_id: UUID | None = None
    clear_assignee: bool = False
    status: Literal["todo", "in_progress", "blocked", "done"] | None = None
    tier: Literal["client", "internal", "restricted"] = "internal"
    effort: int | None = Field(default=None, ge=1, le=13)
    due_at: datetime | None = None

    @model_validator(mode="after")
    def _need_title_to_create(self) -> WorkUpsertInput:
        if self.item_id is None and not self.title:
            raise ValueError("title is required when creating a work item")
        return self


class WorkUpsertOutput(BaseModel):
    id: str
    status: str
    tier: str
    created: bool
    tier_raised_from: str | None = None
    request_id: str


class WorkUpsertTool(BaseTool):
    name: ClassVar[str] = "work_upsert"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["work_upsert"]
    required_scope: ClassVar[str] = "memory.write"
    InputModel: ClassVar[type[BaseModel]] = WorkUpsertInput
    OutputModel: ClassVar[type[BaseModel]] = WorkUpsertOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, WorkUpsertInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            try:
                if inp.item_id is None:
                    res = await create_work_item(
                        conn,
                        tenant_id=ctx.tenant_id,
                        team_id=inp.team_id,
                        title=inp.title or "",
                        detail=inp.detail or "",
                        decision_id=inp.decision_id,
                        assignee_tenant_id=inp.assignee_tenant_id,
                        status=inp.status or "todo",
                        tier=inp.tier,
                        effort=inp.effort or 1,
                        due_at=inp.due_at,
                    )
                    created = True
                else:
                    res = await update_work_item(
                        conn,
                        tenant_id=ctx.tenant_id,
                        team_id=inp.team_id,
                        item_id=inp.item_id,
                        status=inp.status,
                        assignee_tenant_id=inp.assignee_tenant_id,
                        clear_assignee=inp.clear_assignee,
                        title=inp.title,
                        detail=inp.detail,
                        effort=inp.effort,
                    )
                    created = False
            except NotPermittedError as exc:
                raise JsonRpcError(-32000, str(exc), data={"code": "permission_denied"}) from exc
            except NotFoundError as exc:
                raise not_found(str(exc)) from exc
            except ValueError as exc:
                raise JsonRpcError(-32602, str(exc), data={"code": "validation_failed"}) from exc

        return WorkUpsertOutput(**res, created=created, request_id=ctx.request_id)
