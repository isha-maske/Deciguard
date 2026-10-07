"""Plane 4 — Interface. Holds NO access logic.

Any access logic here would be a second gate, and a second gate is a leak.
Every read this plane performs goes through `deciguard.gate`.

Planned modules:
    confirm.py    capture & confirmation UI — the one point of signing
    explorer.py   traverses the already-projected graph
    roles.py      role switcher (demo instrument, labelled as such)
    dashboard.py  Authority Flags, Tier Flags, access statistics
"""
