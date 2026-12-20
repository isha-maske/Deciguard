"""Sign-in for local and demo use, without Cognito.

The system authenticates through AWS Cognito: hosted UI, authorization code,
JWKS, the lot. That is right for production and wrong for a laptop. It needs
either an AWS account or the `cognito-local` sidecar wired correctly, and
until it is, nobody can sign in — so nobody can see anything, so none of the
governance work can be shown to anyone.

This module separates the two halves of access control that Cognito had
glued together:

* **Authentication** — *who are you?* Simplified here to picking a seeded
  user from a list. That is not a security claim; it is an admission that on
  a demo machine there is nothing to authenticate against.
* **Authorization** — *what may you read?* Completely untouched. The session
  this issues is the same `web_sessions` row `/auth/callback` issues, carrying
  the same `tenant_id`. Every downstream read still resolves the role from
  `team_role_assignments`, still passes through the Hard Gate, still obeys the
  tier ceiling. Signing in as the customer and seeing less is the real
  mechanism, not a mock of it.

That split is the point. The thesis is about authorization, and it is
demonstrated honestly here precisely because this file does nothing to it.

**It cannot be left on by accident.** The router is only mounted when
`MEM_MCP_DEMO_LOGIN` is truthy, and it additionally refuses at request time if
a real Cognito issuer is configured — so a deployment that has both set gets
no demo door, rather than the most permissive interpretation of a confusing
configuration. ``tests/unit/test_demo_login_guard.py`` fails the build if
either guard is removed.
"""

from __future__ import annotations

import os
from typing import Any
from uuid import UUID

import asyncpg  # type: ignore[import-untyped]
from fastapi import APIRouter, Cookie, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from mem_mcp.db.tenant_tx import system_tx, tenant_tx
from mem_mcp.logging_setup import get_logger
from mem_mcp.web.sessions import (
    SESSION_COOKIE_NAME,
    SESSION_TTL,
    create_session,
    revoke_session,
)

_log = get_logger("mem_mcp.web.demo_login")

_TRUE = {"1", "true", "yes", "on"}


def demo_login_enabled() -> bool:
    """True when the demo door is open. Read at mount time and per request."""
    return os.environ.get("MEM_MCP_DEMO_LOGIN", "").strip().lower() in _TRUE


def _real_cognito_configured() -> bool:
    """True when a genuine Cognito issuer is configured.

    Belt to the env flag's braces. A deployment that sets both the demo flag
    and a real issuer is a misconfiguration, and the safe reading of a
    misconfiguration is the strict one.
    """
    issuer = os.environ.get("MEM_MCP_COGNITO_ISSUER_URL", "").strip()
    domain = os.environ.get("MEM_MCP_COGNITO_DOMAIN", "").strip()
    local_markers = ("localhost", "127.0.0.1", "cognito-local")
    if issuer and not any(m in issuer for m in local_markers):
        return True
    return bool(domain) and not any(m in domain for m in local_markers)


# Membership, resolved WITHOUT joining `teams`.
#
# There turn out to be three different answers to "is this person in this
# project", and they do not agree:
#
#   team_role_assignments      seven roles; what the Hard Gate reads
#   user_effective_team_access what can_access_team_resource() reads, so what
#                              the RLS on every DeciGuard table reads
#   team_members               three roles (admin/member/viewer); what
#                              current_user_active_team_ids() reads, so what
#                              the RLS on `teams` AND on `memories` reads
#
# A customer, a vendor and a service-bot exist in the first two and cannot be
# represented in the third at all — its CHECK permits only the legacy three.
# So joining `teams` here silently returns nothing for exactly the external
# roles this system is built to protect against, and they appear role-less in
# a sign-in list while being perfectly able to read decisions.
#
# `team_role_assignments` and `roles_catalog` carry no RLS, so the role and
# the project id are always available. The project NAME lives on `teams` and
# may legitimately be invisible; the UI treats it as optional rather than
# pretending the membership does not exist.
_MEMBERSHIP_SQL = """
    SELECT a.parent_team_id AS team_id, r.role_key, te.name
    FROM team_role_assignments a
    JOIN roles_catalog r ON r.id = a.role_id
    LEFT JOIN teams te ON te.id = a.parent_team_id
    WHERE a.member_kind = 'user' AND a.member_id = $1
    ORDER BY a.parent_team_id
"""


class LoginBody(BaseModel):
    tenant_id: UUID


def make_demo_login_router(*, pool: asyncpg.Pool) -> APIRouter:
    """Factory for the demo sign-in router. Mount only when enabled."""
    router = APIRouter()

    def _guard() -> None:
        if not demo_login_enabled() or _real_cognito_configured():
            # 404, not 403: an endpoint that should not exist here should not
            # announce that it exists elsewhere.
            raise HTTPException(status_code=404, detail="not found")

    @router.get("/api/web/demo/users")
    async def list_users() -> Any:
        """Everyone who can be signed in as, with their role in each project.

        Each role is read inside that tenant's own transaction rather than in
        one cross-tenant join. Not for tidiness: `teams` has row-level
        security, so a join that touches it with no tenant context set returns
        nothing and every user comes back role-less — which looked like a bug
        in the seed rather than in the query.

        Reading as each user also means the list cannot claim a role the gate
        would then disagree with: it is the same table, read the same way.
        """
        _guard()
        async with system_tx(pool) as conn:
            tenants = await conn.fetch(
                """
                SELECT t.id, t.email, t.display_name, ti.id AS identity_id
                FROM tenants t
                LEFT JOIN tenant_identities ti ON ti.tenant_id = t.id
                WHERE t.status = 'active'
                ORDER BY t.created_at
                LIMIT 50
                """
            )

        users: list[dict[str, Any]] = []
        for row in tenants:
            async with tenant_tx(pool, row["id"]) as conn:
                membership = await conn.fetchrow(_MEMBERSHIP_SQL + " LIMIT 1", row["id"])
            users.append(
                {
                    "tenant_id": str(row["id"]),
                    "email": row["email"],
                    "name": row["display_name"] or row["email"].split("@")[0],
                    "team_id": str(membership["team_id"]) if membership else None,
                    "team_name": membership["name"] if membership else None,
                    "role": membership["role_key"] if membership else None,
                }
            )

        # Most-privileged first: the demo reads best starting from the owner
        # and working down to the customer.
        order = {
            "owner": 1,
            "admin": 2,
            "member": 3,
            "service-bot": 4,
            "viewer": 5,
            "vendor": 6,
            "customer": 7,
        }
        users.sort(key=lambda u: (order.get(u["role"] or "", 9), u["email"]))
        return {"users": users}

    @router.post("/api/web/demo/login")
    async def login(body: LoginBody, request: Request) -> Response:
        """Issue a real session for the chosen tenant."""
        _guard()
        async with system_tx(pool) as conn:
            row = await conn.fetchrow(
                """
                SELECT t.id, t.email, ti.id AS identity_id
                FROM tenants t
                LEFT JOIN tenant_identities ti ON ti.tenant_id = t.id
                WHERE t.id = $1 AND t.status = 'active'
                """,
                body.tenant_id,
            )
        if row is None:
            raise HTTPException(status_code=404, detail="no such user")

        result = await create_session(
            pool,
            tenant_id=row["id"],
            # A tenant seeded without a linked identity still needs a session;
            # the identity id is provenance on the session row, not authority.
            identity_id=row["identity_id"] or row["id"],
            user_agent=request.headers.get("user-agent"),
            ip_address=request.client.host if request.client else None,
        )
        _log.info("demo_login", tenant_id=str(row["id"]), email=row["email"])

        response = JSONResponse({"ok": True, "email": row["email"]})
        response.set_cookie(
            SESSION_COOKIE_NAME,
            result.raw_value,
            httponly=True,
            # Not Secure: a demo runs on http://localhost, and a Secure cookie
            # is silently dropped there — which looks like a broken login
            # rather than a cookie policy. The production path in web/routes.py
            # sets Secure and is unchanged.
            secure=False,
            samesite="lax",
            max_age=int(SESSION_TTL.total_seconds()),
            path="/",
        )
        return response

    @router.post("/api/web/demo/logout")
    async def logout(mem_session: str | None = Cookie(default=None)) -> Response:
        _guard()
        if mem_session:
            await revoke_session(pool, mem_session)
        response = JSONResponse({"ok": True})
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return response

    @router.get("/api/web/demo/whoami")
    async def whoami(mem_session: str | None = Cookie(default=None)) -> Any:
        """Who the session belongs to, and their role in each project.

        The app shell reads this to show "you are reading as X" on every
        screen. A governed system whose user cannot tell which identity they
        are looking through is one misread away from a wrong conclusion.
        """
        _guard()
        from mem_mcp.web.sessions import lookup_session

        if not mem_session:
            return {"signed_in": False}
        sess = await lookup_session(pool, mem_session)
        if sess is None:
            return {"signed_in": False}
        async with system_tx(pool) as conn:
            me = await conn.fetchrow(
                "SELECT email, display_name FROM tenants WHERE id = $1", sess.tenant_id
            )
        # Same reason as list_users: `teams` is behind RLS, so this read has to
        # happen as the tenant whose teams they are.
        async with tenant_tx(pool, sess.tenant_id) as conn:
            teams = await conn.fetch(_MEMBERSHIP_SQL, sess.tenant_id)
        return {
            "signed_in": True,
            "tenant_id": str(sess.tenant_id),
            "email": me["email"] if me else None,
            "name": (me["display_name"] or me["email"].split("@")[0]) if me else None,
            "teams": [
                {"team_id": str(t["team_id"]), "name": t["name"], "role": t["role_key"]}
                for t in teams
            ],
        }

    return router
