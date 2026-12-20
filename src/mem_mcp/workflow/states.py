"""The decision workflow as an explicit state machine.

    draft -> proposed -> under_review -> signed -> committed -> superseded

* ``rejected`` and ``expired`` are terminal side exits from the early states.
* ``signed`` and ``committed`` happen in ONE database transaction (the commit),
  so the candidate table only ever stores ``committed``. ``signed`` is kept here
  because the transition rule (who may sign) is a rule about that step.
* ``committed`` and ``superseded`` describe graph rows, which are append-only:
  nothing ever transitions OUT of them except committed -> superseded, and that
  is recorded as a SUPERSEDE edge, never as an UPDATE (invariant I5).
"""

from __future__ import annotations

from enum import StrEnum


class DecisionState(StrEnum):
    DRAFT = "draft"
    PROPOSED = "proposed"
    UNDER_REVIEW = "under_review"
    SIGNED = "signed"
    COMMITTED = "committed"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"
    EXPIRED = "expired"


S = DecisionState

TRANSITIONS: dict[DecisionState, frozenset[DecisionState]] = {
    S.DRAFT: frozenset({S.PROPOSED, S.EXPIRED}),
    S.PROPOSED: frozenset({S.UNDER_REVIEW, S.REJECTED, S.EXPIRED}),
    S.UNDER_REVIEW: frozenset({S.SIGNED, S.REJECTED, S.EXPIRED}),
    S.SIGNED: frozenset({S.COMMITTED}),
    S.COMMITTED: frozenset({S.SUPERSEDED}),
    S.SUPERSEDED: frozenset(),
    S.REJECTED: frozenset(),
    S.EXPIRED: frozenset(),
}


class InvalidTransitionError(Exception):
    """The requested state change is not allowed by the workflow."""

    def __init__(self, src: DecisionState, dst: DecisionState) -> None:
        self.src = src
        self.dst = dst
        super().__init__(f"cannot move a decision from {src.value} to {dst.value}")


def ensure_transition(src: DecisionState | str, dst: DecisionState | str) -> None:
    """Raise InvalidTransitionError unless src -> dst is allowed."""
    a, b = DecisionState(src), DecisionState(dst)
    if b not in TRANSITIONS[a]:
        raise InvalidTransitionError(a, b)


def is_terminal(state: DecisionState | str) -> bool:
    return not TRANSITIONS[DecisionState(state)]
