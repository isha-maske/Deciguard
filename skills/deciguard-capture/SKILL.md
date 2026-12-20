---
name: deciguard-capture
description: >-
  Capture decisions from this conversation into DeciGuard. Use when the user
  settles on a course of action after weighing options, reverses an earlier
  choice, or asks to record, log or save a decision. Captures the alternatives,
  constraints and reasoning — not just the choice — and proposes them for a
  human to sign.
---

# Capturing a decision

Most of what a decision was dies in the chat it was made in. The log keeps
"we're going with Postgres"; what is lost is that MySQL and DynamoDB were the
other candidates, that the client's on-prem requirement killed DynamoDB, and
that the deciding argument was pgvector rather than anything about SQL. Six
months later someone asks "why not DynamoDB" and nobody can answer, so the
argument is held again from the beginning.

Your job is to capture the decision *environment*, not the outcome.

What you produce is a **draft**. It is not a record and must never be
described as one until a human with signing rights has signed it. You cannot
sign; the server will refuse you if you try.

## When to capture

Capture when the conversation has **settled** something:

- a choice made after weighing at least one real alternative
- a reversal of something decided earlier — capture it and set
  `supersedes_decision_id` to the decision it replaces
- an explicit "let's go with…", "we've decided…", "record this decision"
- a commitment with consequences: a deadline accepted, a scope cut, a
  dependency taken on

Do **not** capture:

- options still being explored, where nothing has been chosen
- a plan for what to do next, with no alternative considered — that is a task
- preferences, opinions, or facts; those are memories, and the `mem-capture`
  skill handles them
- the same decision twice — call `decision_queue` first and look

When you are unsure whether something was settled, ask. One question costs a
turn; a draft of a decision that was never made costs a reviewer's trust in
every draft after it.

## Never write a decision to memory as well

`mem-capture` writes to a different store, and that store has no visibility
tier: a team-visible memory is readable by **every member of the project**,
including the viewer, the customer and the vendor. A decision has a tier and a
gate in front of it.

So the same sentence in the two stores has opposite consequences. Writing a
decision to memory as well does not give you a second copy of the record; it
gives you one protected copy and one unprotected one, and the unprotected one
is the one the customer reads.

Capture a decision here and only here.

If a memory already states this decision — you or someone else wrote one
earlier in the session — cite it in `memory_ids` with `kind: "records"`. The
signer is then shown, before they pick a tier, that an ungoverned copy exists.
Pass `kind: "informed_by"` for memories that merely fed the decision; those are
a different sentence and may legitimately be wider.

## How to capture

### 1. Retain the turns — `conversation_ingest`

Every claim you make will be checked against the actual conversation, so the
conversation has to be stored first. Send the turns that contain the decision,
the alternatives and the reasoning — usually the handful around where it was
settled, not the whole session.

Send each turn **verbatim**. Not summarised, not tidied, not truncated, not
reformatted. The text you send is hashed and kept, and your quotations are
checked against it character for character. If you clean up a turn here, every
quote you take from it afterwards will fail.

Use a stable `conversation_id` for the whole session so later decisions from
the same chat line up against the same transcript.

You get back a `turn_hash` for each turn. Use those. You cannot compute a
SHA-256 and anything you invent will be rejected — that is the point of
getting them from the server.

### 2. Propose it — `decision_propose`

| Field | What belongs in it |
|---|---|
| `title` | The decision in one line, as a person would say it aloud |
| `choice` | What was actually chosen, specifically |
| `alternatives` | The options genuinely on the table and not taken. One per entry, named plainly. Leave it empty rather than inventing a straw option — an invented alternative makes the decision look more considered than it was |
| `constraints` | What narrowed the field: a budget, a deadline, a client requirement, a policy, an earlier commitment. These become nodes, so that when the constraint changes someone can find every decision standing on it |
| `reasoning` | Why this option beat the others. The deciding argument, not a restatement of the choice |
| `evidence` | At least one span. See below |
| `links` | Edges to decisions already committed: `DEPENDS_ON`, `REFINES`, `IMPLEMENTS`, `CONFLICTS_WITH`, `INFORMED_BY`. Only a human signature creates them |
| `memory_ids` | Memories this decision was built on (`informed_by`) or that already state it (`records`). See above — the second kind is a disclosure the signer needs to know about |
| `tier` | See *Who should see this* |
| `blast_radius` | Roughly how many people or systems this affects. It is checked against the signer's authority and raises an advisory flag, never a block |

### Evidence spans

Each span is a verbatim quote, the conversation id, the turn index, and the
hash you were given. Quote exactly: no ellipses standing in for words you cut,
no fixed typos, no changed punctuation. The quote must be a substring of the
retained turn.

Give a span for the choice itself, and where you can, one for the reasoning
and one for each alternative. A span is what makes a single claim falsifiable:
with one, a reader can check that sentence against what was said; without one,
they can only check whether they trust you.

If a proposal is rejected with `unverified_evidence`, the reply says which
span failed and why. `quote_not_in_turn` almost always means you paraphrased.
Re-read the turn you ingested and quote it again — do not re-send the same
span with a different hash.

### Who should see this — `tier`

- `client` — safe for a client, customer or vendor to read
- `internal` — team only. **The default; use it when unsure**
- `restricted` — owners and admins only

Per-field tiers let one field be more restricted than the decision: a decision
a client may see, whose `reasoning` mentions a competitor, is `tier: "client"`
with `field_tiers: {"reasoning": "internal"}`. A field can be raised above the
decision's tier, never lowered below it.

Nothing you choose here is final — the reviewer may raise or lower it, and if
they lower it the change is flagged for audit. Propose what the content
warrants and let the human decide. Do not propose `client` to be helpful.

## After proposing

Tell the user plainly: what you captured, that it is **awaiting review**, and
who can sign it. Give them the candidate id.

Do not say the decision has been recorded, saved, or stored. It is a draft
until somebody signs it, and the gap between those two states is the entire
point of the system.

## Worked example

> **User:** ok let's just go with Postgres and pgvector. Pinecone's per-month
> cost is more than the whole project budget and the client won't accept
> anything hosted outside their own infrastructure anyway.

1. `conversation_ingest` — that turn plus the two before it where Pinecone and
   Weaviate were compared, verbatim.
2. `decision_propose`:
   - **title:** Use PostgreSQL with pgvector for vector search
   - **choice:** PostgreSQL 16 with the pgvector extension, self-hosted
   - **alternatives:** `["Pinecone", "Weaviate"]`
   - **constraints:** `["Fixed project budget", "Client requires self-hosting on their own infrastructure"]`
   - **reasoning:** Pinecone's monthly cost exceeds the whole project budget,
     and the client will not accept a service hosted outside their own
     infrastructure, which rules out both managed options.
   - **evidence:** the quote `"Pinecone's per-month cost is more than the whole project budget"`
     against that turn, plus a span from the earlier turn where Weaviate was raised.
   - **tier:** `internal` — it names a client requirement.
3. Tell the user: captured as a draft, awaiting a signer, here is the id.

Note what the alternatives field is doing. "We chose Postgres" is recoverable
from the code. That Pinecone and Weaviate were considered and why each was
dropped is recoverable from nowhere else, and it is the thing that stops the
same argument being had again next quarter.
