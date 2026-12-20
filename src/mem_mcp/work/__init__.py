"""Work items and decision discussion: the write path.

Reads live in ``mem_mcp.gate.work`` and ``mem_mcp.gate.discussion``, because
both point at the decision graph and invariant I1 allows exactly one module
family to read it. This package only writes.
"""

from mem_mcp.work.service import (
    NotPermittedError,
    add_comment,
    create_work_item,
    update_work_item,
)

__all__ = [
    "NotPermittedError",
    "add_comment",
    "create_work_item",
    "update_work_item",
]
