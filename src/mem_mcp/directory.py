"""Turning tenant ids into names.

Deliberately *not* part of the Hard Gate, and the reason matters.

The gate's job is to decide which decisions, fields, tasks and comments a
reader may see. By the time anything reaches this module that decision has
already been made and an id has already been disclosed — a decision's
``signed_by``, a task's ``assignee``, a comment's ``author``. This module
turns that id into a name. It cannot widen what the gate disclosed because it
is never given anything the gate withheld, and it reads no decision content
at all. Putting it behind the gate would mean the gate contained a function
with no governance in it, which makes the boundary harder to reason about,
not easier: ``tests/unit/test_gate_boundary.py`` is readable precisely
because everything inside ``gate/`` is a filter.

What it must never become is a lookup the caller can drive. ``resolve`` takes
the ids the caller already holds; it has no search, no listing, and no "who
is in this project" — those would each be a way to enumerate people through a
module with no role check in it. If a screen needs the roster, it asks the
gate, which knows who may see one.

Names come from ``tenants``, which is not a per-tenant table in the
tenant-scope linter's sense, so this read needs no exemption.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from uuid import UUID

from mem_mcp.db.tenant_tx import system_tx

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]


def _initials(name: str) -> str:
    parts = [p for p in name.replace("-", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


async def resolve(
    pool: asyncpg.Pool, ids: Sequence[str | UUID | None]
) -> dict[str, dict[str, Any]]:
    """Map the given tenant ids to display information.

    Ids with no matching row come back as a short id rather than being
    dropped. A task whose assignee has left the organisation should still
    show as assigned to somebody — silently rendering it as unassigned moves
    real work out of the "needs an owner" column, which is the column people
    act on.
    """
    unique: list[UUID] = []
    seen: set[str] = set()
    for raw in ids:
        if raw is None:
            continue
        key = str(raw)
        if key in seen:
            continue
        seen.add(key)
        try:
            unique.append(UUID(key))
        except (ValueError, AttributeError, TypeError):
            continue
    if not unique:
        return {}

    async with system_tx(pool) as conn:
        rows = await conn.fetch(
            "SELECT id, email, display_name FROM tenants WHERE id = ANY($1::uuid[])",
            unique,
        )

    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        email = row["email"] or ""
        name = row["display_name"] or (email.split("@")[0] if email else "Unknown")
        out[str(row["id"])] = {
            "id": str(row["id"]),
            "name": name,
            "email": email,
            "initials": _initials(name),
        }
    for key in seen:
        if key not in out:
            out[key] = {
                "id": key,
                "name": f"Former member ({key[:8]})",
                "email": "",
                "initials": "—",
            }
    return out
