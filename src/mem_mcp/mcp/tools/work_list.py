"""work_list: tasks and progress for a project, through the Hard Gate."""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mem_mcp import directory
from mem_mcp.db import tenant_tx
from mem_mcp.gate import decision_activity, read_work_items
from mem_mcp.mcp.deciguard_descriptions import DECIGUARD_TOOL_DESCRIPTIONS
from mem_mcp.mcp.tools._base import BaseTool, ToolContext
from mem_mcp.mcp.tools._decision_common import not_found


class WorkListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: UUID
    decision_id: UUID | None = None
    limit: int = Field(default=200, ge=1, le=500)


class WorkListOutput(BaseModel):
    team_id: str
    role: str
    tier_ceiling: str
    items: list[dict[str, Any]]
    progress: dict[str, Any]
    people: list[dict[str, Any]]
    activity: list[dict[str, Any]]
    items_withheld: int
    per_person_visible: bool
    request_id: str


class WorkListTool(BaseTool):
    name: ClassVar[str] = "work_list"
    description: ClassVar[str] = DECIGUARD_TOOL_DESCRIPTIONS["work_list"]
    required_scope: ClassVar[str] = "memory.read"
    InputModel: ClassVar[type[BaseModel]] = WorkListInput
    OutputModel: ClassVar[type[BaseModel]] = WorkListOutput

    async def __call__(self, ctx: ToolContext, inp: BaseModel) -> BaseModel:
        assert isinstance(inp, WorkListInput)
        async with tenant_tx(ctx.db_pool, ctx.tenant_id) as conn:
            out = await read_work_items(
                conn,
                tenant_id=ctx.tenant_id,
                team_id=inp.team_id,
                decision_id=inp.decision_id,
                limit=inp.limit,
            )
            if out is None:
                raise not_found("project")
            activity = (
                await decision_activity(conn, tenant_id=ctx.tenant_id, team_id=inp.team_id) or []
            )

        # Names are attached after the gate has decided which ids to disclose.
        # Everything passed to the directory came out of a filtered result, so
        # this cannot widen the answer — see mem_mcp/directory.py.
        ids: list[str] = []
        for item in out["items"]:
            ids += [i for i in (item["assignee"], item["created_by"]) if i]
        ids += [p["tenant_id"] for p in out["people"] if p["tenant_id"]]
        ids += [a["tenant_id"] for a in activity]
        people_by_id = await directory.resolve(ctx.db_pool, ids)

        for item in out["items"]:
            item["assignee_name"] = (
                people_by_id.get(item["assignee"], {}).get("name") if item["assignee"] else None
            )
        for person in out["people"]:
            info = people_by_id.get(person["tenant_id"] or "", {})
            person["name"] = info.get("name", "Unassigned") if person["tenant_id"] else "Unassigned"
            person["initials"] = info.get("initials", "—") if person["tenant_id"] else "—"
        for row in activity:
            row["name"] = people_by_id.get(row["tenant_id"], {}).get("name")

        return WorkListOutput(
            **{
                k: out[k]
                for k in (
                    "team_id",
                    "role",
                    "tier_ceiling",
                    "items",
                    "progress",
                    "people",
                    "items_withheld",
                    "per_person_visible",
                )
            },
            activity=activity,
            request_id=ctx.request_id,
        )
