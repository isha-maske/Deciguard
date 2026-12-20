"""The demo sign-in must not be reachable in a real deployment.

`demo_login.py` replaces Cognito with "pick a user from a list". That is
acceptable on a laptop and catastrophic anywhere else, so the conditions under
which it mounts and answers are themselves worth a test. Two guards, tested
separately, because defence in depth that is never checked is one guard and
one comforting comment.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from mem_mcp.web.demo_login import _real_cognito_configured, demo_login_enabled

SRC = Path(__file__).resolve().parents[2] / "src" / "mem_mcp"


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1", True),
        ("true", True),
        ("TRUE", True),
        ("yes", True),
        ("on", True),
        ("0", False),
        ("false", False),
        ("", False),
        ("maybe", False),
        ("  ", False),
    ],
)
def test_the_flag_is_opt_in_and_nothing_else_opens_it(
    value: str, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anything that is not an explicit yes is a no.

    A typo in a deployment variable must fail closed. `MEM_MCP_DEMO_LOGIN=maybe`
    leaving the door open would be the worst kind of bug: invisible, and only
    discovered by whoever walks through it.
    """
    monkeypatch.setenv("MEM_MCP_DEMO_LOGIN", value)
    assert demo_login_enabled() is expected


def test_absent_flag_means_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEM_MCP_DEMO_LOGIN", raising=False)
    assert demo_login_enabled() is False


@pytest.mark.parametrize(
    "issuer,domain,expected",
    [
        # Real deployments — the demo door must refuse even if the flag is set.
        ("https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_abc", "", True),
        ("", "memsys.auth.ap-south-1.amazoncognito.com", True),
        # Local development.
        ("http://localhost:9229/local_memmcp", "", False),
        ("http://cognito-local:9229/local_memmcp", "", False),
        ("", "localhost:9229", False),
        ("", "127.0.0.1:9229", False),
        # Nothing configured at all.
        ("", "", False),
    ],
)
def test_a_real_cognito_shuts_the_demo_door(
    issuer: str, domain: str, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second guard, independent of the first.

    Setting both the demo flag and a production issuer is a misconfiguration.
    The safe reading of a misconfiguration is the strict one, so the demo door
    loses.
    """
    monkeypatch.setenv("MEM_MCP_COGNITO_ISSUER_URL", issuer)
    monkeypatch.setenv("MEM_MCP_COGNITO_DOMAIN", domain)
    assert _real_cognito_configured() is expected


def test_every_demo_endpoint_calls_the_guard() -> None:
    """Static check: no route in this module may skip `_guard()`.

    The guards above are only worth anything if every handler runs them, and
    "every handler" is the sort of thing that holds until somebody adds the
    next handler. Walking the AST costs nothing and does not forget.
    """
    tree = ast.parse((SRC / "web" / "demo_login.py").read_text(encoding="utf-8"))
    routes: list[str] = []
    unguarded: list[str] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        decorated = any(
            isinstance(d, ast.Call)
            and isinstance(d.func, ast.Attribute)
            and d.func.attr in {"get", "post", "put", "delete", "patch"}
            for d in node.decorator_list
        )
        if not decorated:
            continue
        routes.append(node.name)
        calls_guard = any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_guard"
            for n in ast.walk(node)
        )
        if not calls_guard:
            unguarded.append(node.name)

    assert routes, "found no routes to check — the AST walk is broken, not the module"
    assert unguarded == [], f"demo endpoints missing _guard(): {unguarded}"


def test_the_production_login_path_is_untouched() -> None:
    """`web/routes.py` still owns the real Cognito flow.

    This module adds a door; it must not have quietly replaced the front one.
    """
    routes = (SRC / "web" / "routes.py").read_text(encoding="utf-8")
    assert "/auth/callback" in routes
    assert "exchange_code" in routes
    assert "secure=True" in routes
    assert "demo" not in routes.lower()


def test_demo_login_does_not_decide_authorization() -> None:
    """The module may issue a session; it may not grant a permission.

    If this file ever starts importing the permission matrix or the gate, the
    separation it is built on has gone — authentication would be deciding what
    a role may read, which is the thing the architecture keeps apart.
    """
    text = (SRC / "web" / "demo_login.py").read_text(encoding="utf-8")
    for forbidden in (
        "ROLE_PERMISSIONS",
        "Permission.",
        "from mem_mcp.gate",
        "allowed_tiers",
        "ceiling_for_role",
    ):
        assert forbidden not in text, (
            f"demo_login.py references {forbidden!r}: authentication must not "
            "reach into authorization"
        )
