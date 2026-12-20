"""Retained transcript: the thing that makes an evidence span checkable.

``capture.evidence`` can verify a span against a turn, but only if somebody
kept the turn. Nobody did. This module is the keeper.

It also removes a quiet impossibility in the capture design. ``decision_propose``
demands ``turn_hash`` as 64 hex characters of SHA-256, and the caller it was
written for is a language model, which cannot compute SHA-256. Asking one to
produce a hash gets you a plausible-looking 64-character string that verifies
against nothing. So the agent never sends a hash: it sends the verbatim turn
text, and the server hashes it here. The agent cannot forge what it cannot
compute.

Append-only, and strictly so. ``ingest`` is idempotent on identical text —
re-sending the same turn is a no-op, which matters because an agent will often
re-ingest a window it has already sent — but re-sending *different* text at an
index that is already taken raises. A transcript you can edit after a decision
cites it is not evidence; it is a place to put the version of events that makes
the signature look right.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from mem_mcp.capture.evidence import EvidenceSpan, turn_hash, verify_span

if TYPE_CHECKING:
    import asyncpg  # type: ignore[import-untyped]

Speaker = Literal["user", "assistant", "system", "tool"]

MAX_TURN_CHARS = 200_000


class TranscriptError(ValueError):
    """A turn cannot be retained, or a span cannot be checked against one."""


class TurnConflictError(TranscriptError):
    """This conversation already has a different turn at that index."""


@dataclass(frozen=True)
class TurnIn:
    """One verbatim turn as the agent observed it."""

    turn_index: int
    speaker: Speaker
    text: str

    def __post_init__(self) -> None:
        if self.turn_index < 0:
            raise TranscriptError("turn_index must be >= 0")
        if not self.text.strip():
            raise TranscriptError(f"turn {self.turn_index}: text must not be empty")
        if len(self.text) > MAX_TURN_CHARS:
            raise TranscriptError(
                f"turn {self.turn_index}: text is {len(self.text)} characters, "
                f"the limit is {MAX_TURN_CHARS}"
            )


async def ingest(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    team_id: UUID,
    conversation_id: str,
    turns: list[TurnIn],
    source: str = "mcp",
) -> list[dict[str, Any]]:
    """Retain turns and return the server-computed hash of each.

    Idempotent per (conversation_id, turn_index) when the text is byte-identical.
    Raises TurnConflictError when the index is taken by different text, because
    silently keeping the first version would make the agent believe it had
    stored something it had not, and silently keeping the last would let a
    signed decision's evidence be rewritten underneath it.
    """
    if not conversation_id.strip():
        raise TranscriptError("conversation_id must not be empty")
    if not turns:
        raise TranscriptError("at least one turn is required")

    seen: set[int] = set()
    for t in turns:
        if t.turn_index in seen:
            raise TranscriptError(f"turn_index {t.turn_index} appears twice in one call")
        seen.add(t.turn_index)

    out: list[dict[str, Any]] = []
    for t in sorted(turns, key=lambda x: x.turn_index):
        digest = turn_hash(t.text)
        # ON CONFLICT DO NOTHING rather than DO UPDATE: the table is append-only
        # at the privilege level too (0047 grants SELECT, INSERT and nothing else),
        # so an UPDATE here would fail at the database anyway. Better to be
        # explicit about it than to find out in production.
        row = await conn.fetchrow(
            """
            INSERT INTO conversation_turns
                (team_id, conversation_id, turn_index, speaker, text, turn_hash,
                 source, captured_by_tenant_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (team_id, conversation_id, turn_index) DO NOTHING
            RETURNING turn_hash
            """,
            team_id,
            conversation_id,
            t.turn_index,
            t.speaker,
            t.text,
            digest,
            source,
            tenant_id,
        )
        if row is None:
            existing = await conn.fetchval(
                """
                SELECT turn_hash FROM conversation_turns
                WHERE team_id = $1 AND conversation_id = $2 AND turn_index = $3
                """,
                team_id,
                conversation_id,
                t.turn_index,
            )
            if existing != digest:
                raise TurnConflictError(
                    f"turn {t.turn_index} of conversation {conversation_id!r} is already "
                    f"retained with different text; transcripts are append-only"
                )
            stored = digest
            created = False
        else:
            stored = row["turn_hash"]
            created = True
        out.append(
            {
                "turn_index": t.turn_index,
                "turn_hash": stored,
                "created": created,
            }
        )
    return out


async def fetch_turns(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    conversation_id: str,
    indices: list[int] | None = None,
) -> dict[int, str]:
    """Retained turn text by index. Empty when nothing was retained."""
    if indices is None:
        rows = await conn.fetch(
            """
            SELECT turn_index, text FROM conversation_turns
            WHERE team_id = $1 AND conversation_id = $2
            ORDER BY turn_index
            """,
            team_id,
            conversation_id,
        )
    else:
        rows = await conn.fetch(
            """
            SELECT turn_index, text FROM conversation_turns
            WHERE team_id = $1 AND conversation_id = $2 AND turn_index = ANY($3::int[])
            """,
            team_id,
            conversation_id,
            indices,
        )
    return {r["turn_index"]: r["text"] for r in rows}


@dataclass(frozen=True)
class SpanVerdict:
    """Why one evidence span was accepted or refused."""

    span: EvidenceSpan
    ok: bool
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.span.conversation_id,
            "turn_index": self.span.turn_index,
            "ok": self.ok,
            "reason": self.reason,
        }


async def verify_spans(
    conn: asyncpg.Connection,
    *,
    team_id: UUID,
    spans: list[EvidenceSpan],
) -> list[SpanVerdict]:
    """Check every span against the retained transcript.

    Three ways a span fails, kept apart because they mean different things:

    * ``not_retained`` — nobody kept that turn. The claim may be true; it is
      not checkable, and an unverifiable claim is what the whole evidence
      mechanism exists to refuse.
    * ``hash_mismatch`` — a turn is retained at that index but is not the turn
      the span points at. Someone is citing a different conversation, or a
      renumbered one.
    * ``quote_not_in_turn`` — the turn is right and the quote is not in it.
      This is the fabrication case, and the common one: a model paraphrasing
      what was said and presenting the paraphrase as a quotation.
    """
    verdicts: list[SpanVerdict] = []
    wanted: dict[str, list[int]] = {}
    for s in spans:
        wanted.setdefault(s.conversation_id, []).append(s.turn_index)

    retained: dict[tuple[str, int], str] = {}
    for convo, indices in wanted.items():
        got = await fetch_turns(conn, team_id=team_id, conversation_id=convo, indices=indices)
        for idx, text in got.items():
            retained[(convo, idx)] = text

    for s in spans:
        turn_text = retained.get((s.conversation_id, s.turn_index))
        if turn_text is None:
            verdicts.append(SpanVerdict(s, False, "not_retained"))
        elif turn_hash(turn_text) != s.turn_hash:
            verdicts.append(SpanVerdict(s, False, "hash_mismatch"))
        elif not verify_span(s, turn_text):
            verdicts.append(SpanVerdict(s, False, "quote_not_in_turn"))
        else:
            verdicts.append(SpanVerdict(s, True, "verified"))
    return verdicts
