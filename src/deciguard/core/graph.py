"""Read interface to the decision graph.

INVARIANT I1 — only `deciguard.gate` may import this module.

Enforced by the `single-read-path` contract in `.importlinter`, which runs in
CI on every commit. If you find yourself wanting to import this from web/,
capture/ or identity/, the answer is to go through the gate instead: a second
read path is a leak, and the whole architecture rests on there being one.

Step 2 fills this in. It is here now, empty, so the contract that protects it
is green from the first commit rather than added after the first violation.
"""

from __future__ import annotations
