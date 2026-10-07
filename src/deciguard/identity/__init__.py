"""Plane 0 — Identity, Scope & Authority.

The foundation of both halves of the system: capture binds here, and so does
every read. Nothing in this package may import a higher plane.

Planned modules:
    idp.py                OIDC token verification (Step 5)
    scope_resolver.py     verified identity -> grant set (Step 6)
    authority_registry.py role -> max blast radius, tier ceiling
    agent_registry.py     agent -> owner, granted scope, credential
"""
