"""The Hard Gate (Plane 3): the ONLY module that reads the decision graph store.

Two filters, always in this order, with no model inference anywhere:

1. scope filter (row-level)   - does this decision exist for you at all?
2. tier filter (column-level) - which fields of it may you see?

Every read is written to decision_access_log. tests/unit/test_gate_boundary.py
fails the build if any other module reads the graph tables (invariant I1).
"""

from mem_mcp.gate.discussion import (
    comment_floor,
    effective_comment_tier,
    parent_tier,
    read_comments,
    read_recent_comments,
)
from mem_mcp.gate.graph_read import (
    read_constraint_impact,
    read_graph,
    read_neighbourhood,
)
from mem_mcp.gate.hard_gate import (
    Reader,
    SupersedeTargetError,
    decisions_exist_in_team,
    decisions_with_constraints,
    edge_would_cycle,
    ensure_supersedable,
    find_duplicate,
    list_candidates,
    list_decisions,
    read_candidate,
    read_decision,
    read_project_status,
    resolve_reader,
)
from mem_mcp.gate.memory_bridge import (
    memory_visibility,
    read_decision_memories,
    read_memory_decisions,
    scan_memory_overlap,
)
from mem_mcp.gate.work import (
    assert_item_attachable,
    decision_activity,
    read_work_items,
)

__all__ = [
    "Reader",
    "SupersedeTargetError",
    "assert_item_attachable",
    "comment_floor",
    "decision_activity",
    "decisions_exist_in_team",
    "decisions_with_constraints",
    "edge_would_cycle",
    "effective_comment_tier",
    "ensure_supersedable",
    "find_duplicate",
    "list_candidates",
    "list_decisions",
    "memory_visibility",
    "parent_tier",
    "read_candidate",
    "read_comments",
    "read_constraint_impact",
    "read_decision",
    "read_decision_memories",
    "read_graph",
    "read_memory_decisions",
    "read_neighbourhood",
    "read_project_status",
    "read_recent_comments",
    "read_work_items",
    "resolve_reader",
    "scan_memory_overlap",
]
