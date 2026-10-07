"""Plane 3 — Governance & Projection. The only read path.

Two axes, in this order, in one query:
    1. SCOPE filter  (rows)    — does this decision exist for you at all?
    2. TIER filter   (columns) — of what remains, which fields?

No model inference anywhere in this package. The read path is a pure function
of (grant set, query) and can be tested exhaustively.

Planned modules:
    hard_gate.py        the single read entry point
    projection.py       field-level tier guards
    view_composer.py    per-role templates over already-filtered fields
    context_assembler.py agent recall — ranks only AFTER the scope filter (I6)
    access_log.py       who read what, at which tier, what was withheld
"""
