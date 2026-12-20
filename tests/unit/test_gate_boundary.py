"""Invariant I1: the Hard Gate is the only module that READS the decision graph store.

Walks every .py file under src/mem_mcp, finds SQL string literals, and fails if any file
outside mem_mcp/gate/ selects from the append-only graph tables. Writers (INSERT) are
allowed: decisions/service.py only inserts. A governance claim that is not in CI does
not exist, so this runs on every commit.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "mem_mcp"
# `work_items` and `decision_comments` join this list rather than sitting
# outside it. They are not the append-only graph, but they point at it, and
# invariant I13 says a row that points at a decision is visible only when that
# decision is. That rule is a JOIN against the visible set, so it is only true
# for as long as every read of these tables goes through the same place — the
# exact property this test exists to keep. A task board that queried
# `work_items` directly would look correct and leak the shape of every
# restricted decision in the project.
GRAPH_TABLES = (
    "decisions",
    "decision_edges",
    "decision_ledger",
    "decision_access_log",
    "work_items",
    "decision_comments",
)
READ_RE = re.compile(rf"\b(?:FROM|JOIN)\s+(?:{'|'.join(GRAPH_TABLES)})\b", re.IGNORECASE)


def _sql_literals(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def _readers_outside_gate(root: Path) -> list[str]:
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        if "gate" in path.relative_to(root).parts[:1]:
            continue
        for lineno, text in _sql_literals(path):
            if READ_RE.search(text):
                offenders.append(f"{path.relative_to(root.parent)}:{lineno}")
    return offenders


def test_only_the_gate_reads_the_graph() -> None:
    assert _readers_outside_gate(SRC) == []


def test_the_check_itself_detects_a_violation(tmp_path: Path) -> None:
    """Negative test: prove the lint is not vacuous."""
    bad = tmp_path / "rogue.py"
    bad.write_text('Q = "SELECT id FROM decisions WHERE team_id = $1"\n')
    found = _readers_outside_gate(tmp_path)
    assert len(found) == 1 and found[0].endswith("rogue.py:1")


def test_the_commit_service_only_writes_the_graph() -> None:
    text = (SRC / "decisions" / "service.py").read_text(encoding="utf-8")
    assert "INSERT INTO decisions" in text
    for table in GRAPH_TABLES:
        assert not re.search(rf"\b(UPDATE|DELETE\s+FROM)\s+{table}\b", text, re.IGNORECASE)
