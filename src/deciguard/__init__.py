"""DeciGuard — decision capture with write-time binding and a single read gate.

Package layout mirrors the five planes of Architecture v3.0. Dependencies
point downward only, and `.importlinter` enforces that mechanically.

    web/        Plane 4 — interface. Holds NO access logic.
    gate/       Plane 3 — governance & projection. The only read path.
    core/       Plane 2 — decision graph, ledger, authority.
    capture/    Plane 1 — proposes candidates. Never commits.
    identity/   Plane 0 — identity, scope, authority registries.
"""

__version__ = "0.1.0"
