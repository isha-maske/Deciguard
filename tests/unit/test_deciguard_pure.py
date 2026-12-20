"""Pure-logic tests for the DeciGuard layer: workflow, tiers, authority, evidence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest

from mem_mcp.authority import AuthorityGrant, evaluate_authority, grant_active_at
from mem_mcp.capture.evidence import EvidenceError, EvidenceSpan, turn_hash, verify_span
from mem_mcp.gate.tiers import (
    ROLE_TIER_CEILING,
    allowed_tiers,
    can_read_tier,
    ceiling_for_role,
    split_visible_fields,
    validate_field_tiers,
)
from mem_mcp.workflow import DecisionState, InvalidTransitionError, ensure_transition, is_terminal

T0 = datetime(2026, 1, 1, tzinfo=UTC)


# ----------------------------------------------------------------- workflow
class TestWorkflow:
    def test_happy_path_is_allowed(self) -> None:
        path = ["draft", "proposed", "under_review", "signed", "committed", "superseded"]
        for a, b in pairwise(path):
            ensure_transition(a, b)

    @pytest.mark.parametrize(
        ("src", "dst"),
        [
            ("proposed", "signed"),  # cannot skip review
            ("proposed", "committed"),
            ("under_review", "committed"),  # signed comes first
            ("committed", "proposed"),  # no way back
            ("committed", "under_review"),
            ("rejected", "proposed"),
            ("expired", "under_review"),
            ("superseded", "committed"),
        ],
    )
    def test_illegal_transitions_raise(self, src: str, dst: str) -> None:
        with pytest.raises(InvalidTransitionError):
            ensure_transition(src, dst)

    def test_terminal_states(self) -> None:
        assert is_terminal(DecisionState.SUPERSEDED)
        assert is_terminal("rejected")
        assert is_terminal("expired")
        assert not is_terminal("committed")  # can still be superseded


# ----------------------------------------------------------------- tiers
class TestTiers:
    def test_every_catalog_role_has_a_ceiling(self) -> None:
        from mem_mcp.teams.roles import CORE_ROLE_KEYS

        assert set(ROLE_TIER_CEILING) == set(CORE_ROLE_KEYS)

    def test_unknown_role_reads_nothing(self) -> None:
        assert ceiling_for_role("intruder") is None
        assert ceiling_for_role(None) is None
        assert allowed_tiers(None) == []
        assert not can_read_tier(None, "client")

    @pytest.mark.parametrize(
        ("role", "visible"),
        [
            ("viewer", {"client"}),
            ("customer", {"client"}),
            ("vendor", {"client"}),
            ("member", {"client", "internal"}),
            ("service-bot", {"client", "internal"}),
            ("admin", {"client", "internal", "restricted"}),
            ("owner", {"client", "internal", "restricted"}),
        ],
    )
    def test_role_ceiling_table(self, role: str, visible: set[str]) -> None:
        assert set(allowed_tiers(ceiling_for_role(role))) == visible

    def test_field_may_be_raised_but_not_lowered(self) -> None:
        validate_field_tiers("client", {"reasoning": "internal", "evidence": "restricted"})
        with pytest.raises(ValueError):
            validate_field_tiers("internal", {"reasoning": "client"})
        with pytest.raises(ValueError):
            validate_field_tiers("client", {"not_a_field": "internal"})

    def test_split_visible_fields_withholds_above_ceiling(self) -> None:
        values = {
            "title": "t",
            "choice": "c",
            "reasoning": "r",
            "alternatives": ["a"],
            "constraints": ["k"],
            "evidence": [{"quote": "q"}],
        }
        field_tiers = {
            "reasoning": "internal",
            "alternatives": "internal",
            "evidence": "restricted",
        }
        visible, withheld = split_visible_fields(values, "client", field_tiers, "client")
        assert set(visible) == {"title", "choice", "constraints"}
        assert set(withheld) == {"reasoning", "alternatives", "evidence"}
        visible, withheld = split_visible_fields(values, "client", field_tiers, "internal")
        assert set(withheld) == {"evidence"}
        visible, withheld = split_visible_fields(values, "client", field_tiers, "restricted")
        assert withheld == []


# ----------------------------------------------------------------- authority
class TestAuthority:
    def test_grant_is_time_versioned(self) -> None:
        old = AuthorityGrant("admin", 10, T0, T0 + timedelta(days=10))
        new = AuthorityGrant("admin", 100, T0 + timedelta(days=10), None)
        grants = [old, new]
        assert grant_active_at(grants, T0 + timedelta(days=1)) == old
        assert grant_active_at(grants, T0 + timedelta(days=10)) == new  # boundary: new wins
        assert grant_active_at(grants, T0 + timedelta(days=99)) == new
        assert grant_active_at(grants, T0 - timedelta(days=1)) is None

    def test_verdict_is_advisory_and_never_raises(self) -> None:
        grant = AuthorityGrant("admin", 50, T0)
        assert not evaluate_authority(50, grant).flagged
        over = evaluate_authority(51, grant)
        assert over.flagged and over.reason == "exceeds_authority"
        none = evaluate_authority(0, None)
        assert none.flagged and none.reason == "no_authority_grant"


# ----------------------------------------------------------------- evidence
class TestEvidence:
    TURN = "We looked at Postgres and MongoDB. Let's go with Postgres for the ledger."

    def _span(self, **over: object) -> EvidenceSpan:
        base: dict[str, object] = {
            "quote": "Let's go with Postgres",
            "conversation_id": "conv-1",
            "turn_index": 4,
            "turn_hash": turn_hash(self.TURN),
        }
        base.update(over)
        return EvidenceSpan(**base)  # type: ignore[arg-type]

    def test_valid_span_verifies_against_the_real_turn(self) -> None:
        assert verify_span(self._span(), self.TURN)

    def test_tampered_turn_fails_the_hash(self) -> None:
        assert not verify_span(self._span(), self.TURN.replace("Postgres", "MySQL"))

    def test_quote_not_in_turn_fails_even_with_right_hash(self) -> None:
        assert not verify_span(self._span(quote="Let's go with Oracle"), self.TURN)

    @pytest.mark.parametrize(
        "bad",
        [
            {"quote": "  "},
            {"conversation_id": ""},
            {"turn_index": -1},
            {"turn_hash": "abc"},
            {"turn_hash": "Z" * 64},
        ],
    )
    def test_malformed_spans_are_rejected(self, bad: dict[str, object]) -> None:
        with pytest.raises(EvidenceError):
            self._span(**bad)
