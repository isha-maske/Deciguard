"""The decision explorer — the web surface over the DeciGuard tools.

Every endpoint here builds a ToolContext from the session cookie and calls the
**same MCP tool** an agent would call. That is not a convenience; it is the
reason the web UI can be trusted. A second read path that queried the decision
tables directly would be a second place for the tier ceiling to be applied,
and therefore a second place to forget it — and the forgetting would be
invisible, because the screens would look right. Invariant I1 says exactly one
module reads the graph. A browser is not an exception to it.

So there is no SQL in this file, no role checks, and no decisions about what a
viewer may see. If a field is missing from a response it is because the gate
withheld it, and the response says so in ``fields_withheld``.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg  # type: ignore[import-untyped]
from fastapi import APIRouter, Cookie, HTTPException
from pydantic import BaseModel, Field

from mem_mcp.mcp.errors import JsonRpcError
from mem_mcp.mcp.tools._base import ToolContext
from mem_mcp.mcp.tools._deps import ToolDeps
from mem_mcp.mcp.tools.decision_get import DecisionGetInput, DecisionGetTool
from mem_mcp.mcp.tools.decision_graph import DecisionGraphInput, DecisionGraphTool
from mem_mcp.mcp.tools.decision_link import DecisionLinkInput, DecisionLinkTool
from mem_mcp.mcp.tools.decision_list import DecisionListInput, DecisionListTool
from mem_mcp.mcp.tools.decision_memories import (
    DecisionMemoriesInput,
    DecisionMemoriesTool,
)
from mem_mcp.mcp.tools.decision_queue import DecisionQueueInput, DecisionQueueTool
from mem_mcp.mcp.tools.decision_review import DecisionReviewInput, DecisionReviewTool
from mem_mcp.mcp.tools.decision_sign import DecisionSignInput, DecisionSignTool
from mem_mcp.web.sessions import lookup_session

_READ = frozenset({"memory.read"})
_WRITE = frozenset({"memory.read", "memory.write"})


async def _ctx_from_session(
    pool: asyncpg.Pool,
    mem_session: str | None,
    deps: ToolDeps,
    *,
    scopes: frozenset[str],
) -> ToolContext:
    if not mem_session:
        raise HTTPException(status_code=401, detail="not authenticated")
    sess = await lookup_session(pool, mem_session)
    if sess is None:
        raise HTTPException(status_code=401, detail="invalid session")
    return ToolContext(
        request_id=str(uuid4()),
        tenant_id=sess.tenant_id,
        identity_id=sess.identity_id,
        client_id="web",
        scopes=scopes,
        db_pool=pool,
        deps=deps,
    )


def _http_from_jsonrpc(exc: JsonRpcError) -> HTTPException:
    """Pass the tool's own refusal through instead of flattening it to a 500.

    The interesting failures here are governance failures — "your role lacks
    team.sign_decision", "that candidate has expired", "evidence does not match
    the retained transcript" — and a screen that cannot tell them apart can
    only say "something went wrong", which teaches the user that the system is
    unreliable rather than that they lack an authority.
    """
    data = exc.data if isinstance(exc.data, dict) else {}
    code = data.get("code")
    status = 404 if code == "not_found" else 403 if code == "permission_denied" else 400
    return HTTPException(
        status_code=status,
        detail={"message": str(exc.message), "code": code, "data": data},
    )


class ReviewBody(BaseModel):
    candidate_id: UUID
    action: Literal["open", "reject"] = "open"
    chosen_tier: Literal["client", "internal", "restricted"] | None = None
    field_tiers: dict[str, Literal["client", "internal", "restricted"]] | None = None
    reason: str | None = Field(default=None, max_length=2000)


class SignBody(BaseModel):
    candidate_id: UUID
    allow_duplicate: bool = False


class LinkBody(BaseModel):
    team_id: UUID
    decision_id: UUID
    related_decision_id: UUID
    kind: Literal["DEPENDS_ON", "REFINES", "CONFLICTS_WITH", "IMPLEMENTS", "INFORMED_BY"]


def make_decisions_router(*, pool: asyncpg.Pool, deps: ToolDeps) -> APIRouter:
    """Factory for the /api/web/decisions router."""
    router = APIRouter()

    @router.get("/api/web/decisions")
    async def list_decisions(
        team_id: UUID,
        limit: int = 50,
        include_superseded: bool = False,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_READ)
        try:
            out = await DecisionListTool()(
                ctx,
                DecisionListInput(
                    team_id=team_id, limit=limit, include_superseded=include_superseded
                ),
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.get("/api/web/decisions/graph")
    async def graph(
        team_id: UUID,
        decision_id: UUID | None = None,
        constraint_id: UUID | None = None,
        depth: int = 1,
        limit: int = 200,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        """Registered before /{decision_id} so "graph" is not read as an id."""
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_READ)
        try:
            out = await DecisionGraphTool()(
                ctx,
                DecisionGraphInput(
                    team_id=team_id,
                    decision_id=decision_id,
                    constraint_id=constraint_id,
                    depth=depth,
                    limit=limit,
                ),
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.get("/api/web/decisions/memories")
    async def memories(
        team_id: UUID,
        decision_id: UUID | None = None,
        memory_id: UUID | None = None,
        scan_text: str | None = None,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        """Registered before /{decision_id} so "memories" is not read as an id."""
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_READ)
        try:
            out = await DecisionMemoriesTool()(
                ctx,
                DecisionMemoriesInput(
                    team_id=team_id,
                    decision_id=decision_id,
                    memory_id=memory_id,
                    scan_text=scan_text,
                ),
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.get("/api/web/decisions/queue")
    async def queue(
        team_id: UUID,
        limit: int = 50,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_READ)
        try:
            out = await DecisionQueueTool()(ctx, DecisionQueueInput(team_id=team_id, limit=limit))
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.get("/api/web/decisions/{decision_id}")
    async def get_decision(
        decision_id: UUID,
        team_id: UUID,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_READ)
        try:
            out = await DecisionGetTool()(
                ctx, DecisionGetInput(team_id=team_id, decision_id=decision_id)
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.post("/api/web/decisions/review")
    async def review(
        body: ReviewBody,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_WRITE)
        try:
            out = await DecisionReviewTool()(
                ctx,
                DecisionReviewInput(
                    candidate_id=body.candidate_id,
                    action=body.action,
                    chosen_tier=body.chosen_tier,
                    field_tiers=body.field_tiers,
                    reason=body.reason or "",
                ),
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.post("/api/web/decisions/sign")
    async def sign(
        body: SignBody,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        """The signature. The one action in this file that creates a record.

        It is a POST from a browser form, which is to say it is exactly the
        kind of request CSRF exists for — the router is mounted behind the
        same CSRF check as the other mutating web endpoints.
        """
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_WRITE)
        try:
            out = await DecisionSignTool()(
                ctx,
                DecisionSignInput(
                    candidate_id=body.candidate_id, allow_duplicate=body.allow_duplicate
                ),
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    @router.post("/api/web/decisions/link")
    async def link(
        body: LinkBody,
        mem_session: str | None = Cookie(default=None),
    ) -> Any:
        ctx = await _ctx_from_session(pool, mem_session, deps, scopes=_WRITE)
        try:
            out = await DecisionLinkTool()(
                ctx,
                DecisionLinkInput(
                    team_id=body.team_id,
                    decision_id=body.decision_id,
                    related_decision_id=body.related_decision_id,
                    kind=body.kind,
                ),
            )
        except JsonRpcError as exc:
            raise _http_from_jsonrpc(exc) from exc
        return out.model_dump(mode="json")

    return router
