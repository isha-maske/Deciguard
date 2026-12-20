"""Authority: role -> maximum blast radius, evaluable as of any past time."""

from mem_mcp.authority.registry import (
    AuthorityGrant,
    AuthorityVerdict,
    evaluate_authority,
    get_authority,
    grant_active_at,
    set_authority,
)

__all__ = [
    "AuthorityGrant",
    "AuthorityVerdict",
    "evaluate_authority",
    "get_authority",
    "grant_active_at",
    "set_authority",
]
