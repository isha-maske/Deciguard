"""Evidence spans: what makes a signed decision falsifiable.

Every extracted claim carries the verbatim quote, where it came from
(conversation id + turn index) and a hash of the whole turn. Anyone holding the
retained transcript can later check the span: the turn must hash to
``turn_hash`` and must contain ``quote``. Without spans, "provenance" would only
be signature metadata and a signed record could never be checked.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class EvidenceError(ValueError):
    """An evidence span is malformed."""


def turn_hash(turn_text: str) -> str:
    """SHA-256 (hex) of the exact turn text, UTF-8 encoded."""
    return hashlib.sha256(turn_text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvidenceSpan:
    quote: str
    conversation_id: str
    turn_index: int
    turn_hash: str

    def __post_init__(self) -> None:
        if not self.quote.strip():
            raise EvidenceError("quote must not be empty")
        if not self.conversation_id.strip():
            raise EvidenceError("conversation_id must not be empty")
        if self.turn_index < 0:
            raise EvidenceError("turn_index must be >= 0")
        if not _HASH_RE.match(self.turn_hash):
            raise EvidenceError("turn_hash must be 64 lowercase hex characters (sha-256)")

    def as_dict(self) -> dict[str, Any]:
        return {
            "quote": self.quote,
            "conversation_id": self.conversation_id,
            "turn_index": self.turn_index,
            "turn_hash": self.turn_hash,
        }


def verify_span(span: EvidenceSpan, turn_text: str) -> bool:
    """True when ``turn_text`` is the turn the span points at and contains the quote."""
    return turn_hash(turn_text) == span.turn_hash and span.quote in turn_text
