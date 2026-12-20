"""Tasks and decision discussion for the browser.

Same discipline as ``handlers/decisions.py``: every endpoint builds a
ToolContext from the session cookie and calls the **same MCP tool** an agent
would call. No SQL here, no role checks, no decisions about what anyone may
see. A dashboard is the single most tempting place to add "just one quick
query" — it needs counts, and counts feel harmless — and that is exactly how
a second read path with no tier ceiling gets born. There is no second path.

Routes are mounted under ``/api/web/work`` and ``/api/web/comments`` rather
than nested under ``/api/web/decisions/{id}/...``. Nesting would put a second
router's paths underneath an existing ``/{decision_id}`` route, where FastAPI
resolves by registration order across routers — an ordering bug waiting for
the day someone reorders two ``include_router`` calls in main.py and
``/api/web/decisions/comments`` starts being parsed as a decision id.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import asyncpg  # type: ignore[import-untyped]
from fastapi import APIRouter, Cookie, HTTPException
from pydantic import BaseModel, Field

from mem_mcp.mcp.errors import JsonRpcError
from mem_mcp.mcp.tools._deps import ToolDeps
from mem_mcp.mcp.tools.decision_comments import (
    DecisionCommentsInput,
    DecisionCommentsTool,
)
from mem_mcp.mcp.tools.work_list import WorkListInput, WorkListTool
from mem_mcp.mcp.tools.work_upsert import WorkUpsertInput, WorkUpsertTool
from mem_mcp.web.handlers.decisions import _ctx_from_session, _http_from_jsonrpc

_READ = frozenset({"memory.read"})
_WRITE = frozenset({"memory.read", "memory.write"})


class WorkBody(BaseModel):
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


class CommentBody(BaseModel):
    team_id: UUID
    decision_id: UUID
    body: str = Field(min_length=1, max_length=4000)
    tier: Literal["client", "internal", "restricted"] = "client"
    kind: Literal["comment", "suggestion", "question"] = "comment"
    parent_id: UUID | None = None


def make_work_router(*, pool: asyncpg.Pool, deps: ToolDeps) -> APIRouter:
    router = APIRouter()

    @router.get("/api/web/work")
    async def list_work(
        team_id: UUID,
        decision_id: UUID | None = None,
        limit: int = 200,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_READ)
        try:
            out = await WorkListTool()(
                ctx, WorkListInput(team_id=team_id, decision_id=decision_id, limit=limit)
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.post("/api/web/work")
    async def upsert_work(
        body: WorkBody,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_WRITE)
        try:
            out = await WorkUpsertTool()(ctx, WorkUpsertInput(**body.model_dump()))
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return out.model_dump(mode="json")

    @router.get("/api/web/comments")
    async def list_comments(
        team_id: UUID,
        decision_id: UUID | None = None,
        limit: int = 20,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        """One decision's thread, or — with no decision_id — the project feed."""
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_WRITE)
        try:
            out = await DecisionCommentsTool()(
                ctx,
                DecisionCommentsInput(
                    team_id=team_id, decision_id=decision_id, limit=limit
                ),
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.post("/api/web/comments")
    async def add_comment_route(
        body: CommentBody,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_WRITE)
        try:
            out = await DecisionCommentsTool()(ctx, DecisionCommentsInput(**body.model_dump()))
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    return router
