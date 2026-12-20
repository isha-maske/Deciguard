"""Shared helpers for the DeciGuard tools."""

from __future__ import annotations

from typing import Any

from mem_mcp.decisions import (
    DecisionError,
    DuplicateDecisionError,
    InvalidStateError,
    NotFoundError,
    PermissionDeniedError,
    UnverifiedEvidenceError,
    ValidationFailedError,
)
from mem_mcp.mcp.errors import JsonRpcError


def to_rpc(exc: DecisionError) -> JsonRpcError:
    """Map a workflow error to a JSON-RPC error (same conventions as the memory tools)."""
    data = {"code": exc.code, **exc.data}
    # Checked before ValidationFailedError's branch only because it is the one
    # refusal the caller can act on without a human: the per-span verdicts say
    # which quote missed and why, so an agent can re-read the turn and re-quote
    # it. Flattening it into "internal error" would turn a correctable mistake
    # into a dead end, which is how a capture path quietly stops being used.
    if isinstance(exc, UnverifiedEvidenceError):
        return JsonRpcError(-32602, exc.message, data=data)
    if isinstance(exc, NotFoundError | ValidationFailedError):
        return JsonRpcError(-32602, exc.message, data=data)
    if isinstance(exc, PermissionDeniedError | InvalidStateError | DuplicateDecisionError):
        return JsonRpcError(-32000, exc.message, data=data)
    return JsonRpcError(-32603, "internal error")


def not_found(what: str) -> JsonRpcError:
    """One opaque answer for 'does not exist' and 'not visible to you'."""
    return JsonRpcError(
        -32602,
        f"{what} not found",
        data={
            "code": "not_found",
            "errors": [{"path": "id", "message": "not found in your scope"}],
        },
    )


async def attach_people(pool: Any, views: list[dict[str, Any]]) -> None:
    """Add `signed_by_name` / `proposed_by_name` to decision views, in place.

    Called after the gate has shaped each view, so it can only name ids the
    gate chose to disclose: a client-ceiling view has no ``signed_by`` key at
    all and comes back from here unchanged. See mem_mcp/directory.py for why
    this lookup is not itself part of the gate.
    """
    from mem_mcp import directory

    ids = [v[k] for v in views for k in ("signed_by", "proposed_by") if v.get(k)]
    if not ids:
        return
    people = await directory.resolve(pool, ids)
    for view in views:
        for key in ("signed_by", "proposed_by"):
            if view.get(key):
                view[f"{key}_name"] = people.get(view[key], {}).get("name")
