"""Pure logic of the capture and graph layer: no database, no fixtures.

Everything here is a function whose behaviour is a design claim. The database
tests in ``tests/integration/test_capture_and_graph.py`` check that those
claims survive contact with PostgreSQL, RLS and real roles.
"""

from __future__ import annotations

import pytest

from mem_mcp.capture.evidence import turn_hash, verify_span
from mem_mcp.capture.transcript import MAX_TURN_CHARS, TranscriptError, TurnIn
from mem_mcp.decisions.constraints import normalize_label
from mem_mcp.decisions.links import (
    ACYCLIC_KINDS,
    LINK_KINDS,
    MAX_LINKS_PER_CANDIDATE,
    LinkError,
    parse_links,
)
from mem_mcp.gate.tiers import (
    allowed_tiers,
    ceiling_for_role,
    effective_field_tiers,
    tier_rank,
)


# ----------------------------------------------------------------- hashing
def test_the_hash_is_of_the_exact_text() -> None:
    """Whitespace is not noise here.

    ``memory.normalize`` deliberately collapses whitespace before hashing, so
    that two memories differing only in spacing dedupe. Evidence must do the
    opposite: a span points at one exact turn, and if the hash ignored spacing
    then a reworded turn could still verify. The two hashes are different
    functions for different jobs, and this test pins that they stay different.
    """
    assert turn_hash("we chose Postgres") != turn_hash("we  chose Postgres")
    assert turn_hash("we chose Postgres") != turn_hash("We chose Postgres")
    assert turn_hash("x") == turn_hash("x")
    assert len(turn_hash("x")) == 64


def test_a_quote_must_actually_be_in_the_turn() -> None:
    from mem_mcp.capture.evidence import EvidenceSpan

    text = "I think we should use Postgres, mainly for pgvector."
    good = EvidenceSpan(
        quote="use Postgres, mainly for pgvector",
        conversation_id="c1",
        turn_index=0,
        turn_hash=turn_hash(text),
    )
    assert verify_span(good, text)

    # The fabrication case: a fluent paraphrase of something really said.
    # It is the common failure, not a rare one — a model summarising is doing
    # its job, and the only thing that distinguishes a summary from a quote is
    # a check like this one.
    paraphrase = EvidenceSpan(
        quote="we should use Postgres because of pgvector",
        conversation_id="c1",
        turn_index=0,
        turn_hash=turn_hash(text),
    )
    assert not verify_span(paraphrase, text)

    # Right quote, wrong turn.
    assert not verify_span(good, "a completely different turn")


# ----------------------------------------------------------------- turns
def test_a_turn_must_carry_something() -> None:
    with pytest.raises(TranscriptError):
        TurnIn(turn_index=0, speaker="user", text="   ")
    with pytest.raises(TranscriptError):
        TurnIn(turn_index=-1, speaker="user", text="hello")
    with pytest.raises(TranscriptError):
        TurnIn(turn_index=0, speaker="user", text="x" * (MAX_TURN_CHARS + 1))
    TurnIn(turn_index=0, speaker="user", text="hello")  # fine


# ----------------------------------------------------------------- links
def test_link_payloads_are_validated_before_they_reach_the_database() -> None:
    uid = "00000000-0000-0000-0000-000000000000"
    ok = parse_links([{"kind": "DEPENDS_ON", "decision_id": uid}])
    assert ok[0][0] == "DEPENDS_ON"

    with pytest.raises(LinkError):
        parse_links([{"kind": "CAUSES", "decision_id": uid}])
    with pytest.raises(LinkError):
        parse_links([{"kind": "DEPENDS_ON", "decision_id": "not-a-uuid"}])
    with pytest.raises(LinkError):
        parse_links("DEPENDS_ON")
    with pytest.raises(LinkError):
        parse_links([{"kind": "DEPENDS_ON", "decision_id": uid}] * (MAX_LINKS_PER_CANDIDATE + 1))


def test_supersede_is_not_reachable_as_an_ordinary_link() -> None:
    """SUPERSEDE retires a decision; it is not an annotation.

    It has its own path, with a supersedability check and a duplicate check
    attached to it. If it could also arrive through ``links``, a decision
    could be retired without either — so the kind is simply absent from the
    set a link may take.
    """
    assert "SUPERSEDE" not in LINK_KINDS
    with pytest.raises(LinkError):
        parse_links([{"kind": "SUPERSEDE", "decision_id": "00000000-0000-0000-0000-000000000000"}])


def test_duplicate_links_collapse_rather_than_failing() -> None:
    same = {"kind": "REFINES", "decision_id": "11111111-1111-1111-1111-111111111111"}
    assert len(parse_links([same, same, same])) == 1


def test_only_the_orderable_kinds_are_held_acyclic() -> None:
    """CONFLICTS_WITH is symmetric: A conflicts with B and B with A is not a bug.

    Forcing it acyclic would make the second edge unrecordable and quietly
    turn a mutual conflict into a one-way one.
    """
    assert ACYCLIC_KINDS == {"DEPENDS_ON", "REFINES", "IMPLEMENTS"}
    assert "CONFLICTS_WITH" not in ACYCLIC_KINDS
    assert "INFORMED_BY" not in ACYCLIC_KINDS


# ----------------------------------------------------------------- constraints
def test_constraint_labels_dedupe_on_shape_not_on_meaning() -> None:
    assert normalize_label("Must run on-prem") == normalize_label("  must  run On-Prem ")
    # Two constraints that mean the same thing stay two nodes. Merging them is
    # a judgement, and a judgement made automatically would silently fuse two
    # governed records on a guess.
    assert normalize_label("must run on-prem") != normalize_label("cannot use the cloud")


# ----------------------------------------------------------------- tiers
def test_field_tiers_default_to_the_row_tier() -> None:
    eff = effective_field_tiers("internal", {"reasoning": "restricted"})
    assert eff["reasoning"] == "restricted"
    assert eff["choice"] == "internal"
    assert eff["constraints"] == "internal"


def test_an_unknown_role_reads_nothing() -> None:
    """Deny by default, including for a role nobody has defined yet.

    A role added to the catalog but forgotten here gets no ceiling and
    therefore no rows — the failure is total and obvious, rather than partial
    and quiet.
    """
    assert ceiling_for_role("marketing_head") is None
    assert allowed_tiers(None) == []
    assert allowed_tiers(ceiling_for_role("viewer")) == ["client"]
    assert allowed_tiers(ceiling_for_role("member")) == ["client", "internal"]
    assert allowed_tiers(ceiling_for_role("owner")) == ["client", "internal", "restricted"]
    assert tier_rank("client") < tier_rank("internal") < tier_rank("restricted")
