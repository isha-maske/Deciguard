"""Role -> permission matrix for the DeciGuard permissions."""

from __future__ import annotations

import pytest

from mem_mcp.auth.permissions import ROLE_PERMISSIONS, Permission

P = Permission


@pytest.mark.parametrize(
    ("role", "propose", "sign", "read", "authority"),
    [
        ("owner", True, True, True, True),
        ("admin", True, True, True, True),
        ("member", True, False, True, False),  # Contributor: proposes, never signs
        ("service-bot", True, False, True, False),  # agent: proposes, never signs
        ("viewer", False, False, True, False),
        ("customer", False, False, True, False),
        ("vendor", False, False, True, False),
    ],
)
def test_decision_permissions(
    role: str, propose: bool, sign: bool, read: bool, authority: bool
) -> None:
    perms = ROLE_PERMISSIONS[role]
    assert (P.TEAM_PROPOSE_DECISION in perms) is propose
    assert (P.TEAM_SIGN_DECISION in perms) is sign
    assert (P.TEAM_READ_DECISION in perms) is read
    assert (P.TEAM_MANAGE_AUTHORITY in perms) is authority


def test_no_system_role_can_sign_decisions() -> None:
    """system_admin / system_support carry no team permissions (spec section 2)."""
    for role in ("system_admin", "system_support"):
        assert P.TEAM_SIGN_DECISION not in ROLE_PERMISSIONS[role]
