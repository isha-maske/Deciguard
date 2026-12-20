"""Visibility tiers and the role -> tier-ceiling rule (pure, no I/O).

Tiers, from least to most restricted:

    client      may be shown to a client / customer / vendor / viewer
    internal    team members only
    restricted  owners and admins only

A role may read a row or field only if its tier is at or below the role's
ceiling. An unknown role has NO ceiling and reads nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

Tier = Literal["client", "internal", "restricted"]

TIER_ORDER: Final[tuple[str, ...]] = ("client", "internal", "restricted")

ROLE_TIER_CEILING: Final[dict[str, str]] = {
    "viewer": "client",
    "customer": "client",
    "vendor": "client",
    "member": "internal",
    "service-bot": "internal",
    "admin": "restricted",
    "owner": "restricted",
}

# Fields of a decision that carry their own tier.
DECISION_FIELDS: Final[tuple[str, ...]] = (
    "title",
    "choice",
    "reasoning",
    "alternatives",
    "constraints",
    "evidence",
)


def tier_rank(tier: str) -> int:
    try:
        return TIER_ORDER.index(tier)
    except ValueError as exc:
        raise ValueError(f"unknown tier: {tier!r}") from exc


def ceiling_for_role(role_key: str | None) -> str | None:
    """Highest tier the role may read, or None when the role may read nothing."""
    if role_key is None:
        return None
    return ROLE_TIER_CEILING.get(role_key)


def can_read_tier(ceiling: str | None, tier: str) -> bool:
    return ceiling is not None and tier_rank(tier) <= tier_rank(ceiling)


def allowed_tiers(ceiling: str | None) -> list[str]:
    """Every tier at or below the ceiling (empty when there is no ceiling)."""
    if ceiling is None:
        return []
    return [t for t in TIER_ORDER if tier_rank(t) <= tier_rank(ceiling)]


def effective_field_tiers(row_tier: str, field_tiers: dict[str, str]) -> dict[str, str]:
    """Tier of every decision field: its own override, else the row tier."""
    return {f: field_tiers.get(f, row_tier) for f in DECISION_FIELDS}


def validate_field_tiers(row_tier: str, field_tiers: dict[str, str]) -> None:
    """A field may be raised above the row tier, never lowered below it."""
    for name, tier in field_tiers.items():
        if name not in DECISION_FIELDS:
            raise ValueError(f"unknown field in field_tiers: {name!r}")
        if tier_rank(tier) < tier_rank(row_tier):
            raise ValueError(
                f"field {name!r} cannot be less restricted ({tier}) than the decision ({row_tier})"
            )


def split_visible_fields(
    values: Mapping[str, object], row_tier: str, field_tiers: dict[str, str], ceiling: str | None
) -> tuple[dict[str, object], list[str]]:
    """Tier filter (column-level): (visible fields, names of withheld fields)."""
    eff = effective_field_tiers(row_tier, field_tiers)
    visible: dict[str, object] = {}
    withheld: list[str] = []
    for name in DECISION_FIELDS:
        if can_read_tier(ceiling, eff[name]):
            visible[name] = values[name]
        else:
            withheld.append(name)
    return visible, withheld
