"""Serve the client-side skill files over HTTP.

`docs/INVITE.md` and the `/skills` page both tell beta users to run

    claude skill install https://memapp.dheemantech.in/skills/mem-capture

and nothing has ever served that path. Caddy routes `/skills/*` to the API,
the API had no handler for it, so every user following the invite got a 404 at
step 2. The skills themselves were fine — they were simply unreachable.

This is here rather than in the Next app because Caddy already sends
`/skills/*` to the API, and because the files live next to the server code: a
skill and the tools it calls should be shipped and versioned together, or the
instructions drift from the contract they describe.

The directory is a fixed set of files in the repository, not user content.
The name is still validated and the resolved path still checked against the
root, because "it is not user content" is a statement about today's
deployment, and path traversal is a cheap thing to be wrong about.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

# src/mem_mcp/web/handlers/skill_files.py -> repository root
_ROOT = Path(__file__).resolve().parents[4] / "skills"
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def make_skill_files_router(*, root: Path | None = None) -> APIRouter:
    """Factory for the public /skills/<name> router."""
    base = (root or _ROOT).resolve()
    router = APIRouter()

    @router.get("/skills/{name}", response_class=PlainTextResponse)
    async def get_skill(name: str) -> PlainTextResponse:
        """The SKILL.md for one skill, as markdown.

        Public and unauthenticated: a skill file is instructions for a client,
        contains no tenant data, and is already quoted in the public invite.
        Requiring a token here would mean a user cannot install the skill until
        after they have connected the client the skill is for.
        """
        if not _NAME.match(name):
            raise HTTPException(status_code=404, detail="skill not found")
        path = (base / name / "SKILL.md").resolve()
        # Belt and braces: the regex already forbids separators and dots.
        if not path.is_file() or base not in path.parents:
            raise HTTPException(status_code=404, detail="skill not found")
        return PlainTextResponse(
            path.read_text(encoding="utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Cache-Control": "public, max-age=300",
                "Content-Disposition": f'inline; filename="{name}-SKILL.md"',
            },
        )

    @router.get("/skills")
    async def list_skills() -> dict[str, list[dict[str, str]]]:
        """Every installable skill. Used by the web page and useful on its own."""
        found = []
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if (child / "SKILL.md").is_file() and _NAME.match(child.name):
                    found.append({"name": child.name, "url": f"/skills/{child.name}"})
        return {"skills": found}

    return router
