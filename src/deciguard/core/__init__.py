"""Plane 2 — Decision Graph Core.

One relational instance. Graph write, ledger append and authority evaluation
happen in ONE transaction (I4) — which is why this is one Postgres and not
two stores.

Planned modules:
    graph.py      read interface. ONLY `deciguard.gate` may import this (I1).
    commit.py     the write path, called by Plane 4 after a human signs.
    ledger.py     append-only, hash-chained.
    authority.py  blast radius vs authority at signing time -> Authority Flag.
    tiers.py      classifier-proposed vs signer-chosen -> Tier Flag.
    supersede.py  duplicate / contradiction check before commit.
"""
