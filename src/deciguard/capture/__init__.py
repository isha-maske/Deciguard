"""Plane 1 — Capture. Proposes candidates; never commits.

I2: this package holds no write interface and no read interface to the
decision graph. `.importlinter` forbids importing `deciguard.core` or
`deciguard.gate` from here, so it is not a rule to remember — it will not
import. The commit is initiated by the confirmation layer in Plane 4, after
a human has signed.

Planned modules:
    adapters.py    chat export / pasted text / meeting notes -> one shape
    trigger.py     two-stage detector (rules, then a small model)
    window.py      how far back from the trigger turn is relevant
    extract.py     LLM draft + evidence spans + proposed blast radius
    classify.py    per-field tier proposal, rule floor first
    candidates.py  staging store, TTL expiry
"""
