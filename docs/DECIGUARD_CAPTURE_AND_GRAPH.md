# DeciGuard: capture from a chat, and the graph over what was captured

This layer sits on top of the governance work in migration 0046. That work
built the spine — candidates, signed decisions, the Hard Gate, a ledger, an
access log — and proved the central claim: 0% field leakage across the
role-by-field matrix, against 37.5% for a prompt-filtered baseline.

Three things it left open are what this adds, and each one turned out to
have a governance consequence rather than being plumbing.

---

## 1. Transcripts are retained, and evidence is checked against them

### The problem, which was worse than "not done yet"

`decision_propose` required an evidence span: a verbatim quote, a conversation
id, a turn index, and the SHA-256 hash of the turn. `capture/evidence.py`
could verify such a span against a turn. Two things were wrong with that.

**Nobody retained the turn.** `verify_span` had no caller and could never
have one. The hash was decoration: a signed decision carried a number that
nothing could be checked against.

**The intended caller could not produce the hash.** The capture path was
designed for an agent, and a language model cannot compute SHA-256. Asked for
one, it produces a plausible 64-character string that verifies against
nothing. The tool was, in practice, unusable by the only caller it was for.

### What now happens

`conversation_ingest` takes the turns verbatim, stores them append-only in
`conversation_turns`, and returns the server-computed hash of each. The agent
sends text; the server does the arithmetic. Then `decision_propose` checks
every span against the retained turn **before staging anything**, and refuses
the whole proposal if any span fails, with a per-span reason:

| reason | what it means |
|---|---|
| `not_retained` | nobody kept that turn — the claim may be true and is not checkable |
| `hash_mismatch` | a turn exists at that index but is not the one cited |
| `quote_not_in_turn` | the turn is right and the quote is not in it — **the fabrication case** |

`quote_not_in_turn` is the common one, and it is not usually malice. A model
summarising is doing its job; the only thing separating a summary from a
quotation is a check. Now there is one.

**Why it refuses rather than flags.** Everything else in DeciGuard that could
block is advisory — authority and tier mismatches raise flags and never stop
a signature, because a system that refuses at the moment of need gets routed
around. Evidence is the exception, and deliberately so. A flag means a human
decides; here the human is exactly who is being misled. A reviewer shown a
fluent paraphrase beside a decision has no way to tell it from a quotation,
so leaving it to their judgement puts the decision where it cannot be made.

**Why it is checked at propose time, not at signing.** Verifying at signing
would mean a reviewer reads unchecked quotations and forms a view before
anything is tested. By then the damage is done whichever way the check comes
out.

> **Invariant I11** — every evidence span is verified against a retained turn
> at propose time; an unverifiable span is refused, and nothing is staged.

This is what gives design principle P6 — *the AI is a productivity component,
not a trust component* — something enforceable. The model's judgement about
what a decision means is accepted, because no machine can check it. Its
claims about what was said are not, because a machine can.

The transcript is append-only at the privilege level as well as in code
(migration 0047 grants `SELECT, INSERT` and nothing else). A transcript that
can be edited after a decision cites it is not evidence; it is a place to put
whichever version of events makes the signature look justified, which is
worse than no transcript, because it carries the authority of a record
without the properties of one.

---

## 2. Decisions form a graph, and the graph leaks differently from a list

### The problem

Migration 0046 pinned `decision_edges.kind` to `SUPERSEDE`. That makes the
store a version chain, not a graph. "What does this decision depend on", "what
conflicts with it", "what else did this constraint shape" had no
representation at all.

### What now happens

`kind` widens to `SUPERSEDE`, `DEPENDS_ON`, `REFINES`, `IMPLEMENTS`,
`CONFLICTS_WITH`, `INFORMED_BY`. Constraints are promoted from a JSONB list on
one row to nodes in their own right.

**Who may write an edge.** An edge is an assertion about two signed records,
and a reviewer who trusts the graph stops reading at the edges — so an edge
carries the weight of the decisions it joins. Agents propose edges inside
`decision_propose`; the human **signature** creates them, in the same
transaction that creates the decision. There is no path by which an agent
writes an edge. `decision_link` adds one between already-committed decisions
and needs signing rights.

`SUPERSEDE` is deliberately not available as an ordinary link. It retires a
decision and has its own path with its own supersedability and duplicate
checks; a side door into it would mean a decision could be retired without
them.

### Two leaks a flat read never had

**An edge is a disclosure.** If a client-visible decision depends on a
restricted one, drawing that edge tells the client a restricted decision
exists, roughly when it was signed, and what it sits next to. The row filter
removed the node; a naive edge puts back its silhouette.

So an edge is returned only when **both** of its endpoints are visible. Both
joins happen in SQL against the same visible set the row filter produced, so
an invisible decision's id never enters the process.

**Derived structure inherits the column filter.** A constraint node is
reachable from the decisions it shaped. If a reader may see decision D but
not D's `constraints` field, a constraint node hanging off D hands over —
through the graph — the exact column the tier filter just withheld. Field
tiers are not a property of one `SELECT`; they are a property of the field,
and anything derived from it inherits them.

Degrees are counted over the visible set, never the true set. "This constraint
shaped 7 decisions" shown to a reader who can see 2 is a leak with a number
attached.

> **Invariant I12** — an edge is visible only when both of its endpoints are;
> a constraint only through a decision that is visible *and* whose
> `constraints` field is within the reader's ceiling. Degrees count only what
> the reader can see.

### A near-miss worth recording

The first version of the edge-leakage test passed with the SQL join deleted.

`read_graph` also trims edges whose endpoints fell outside the node page — a
pagination concern — and that trim removes an above-ceiling endpoint as a side
effect. So the test proved the payload was clean; it did not prove the gate
was what cleaned it. Two guards where one is load-bearing and the other is
invisible is not defence in depth, it is one guard and one illusion.

The tier guard is now tested directly against `_edges`, where only the join
can save it. Deleting the join fails that test. Both guards are kept — belt
and braces is right for a leak — but each is now covered on its own.

This is the second time in this project a check turned out to be vacuous (the
first was `lint-imports` exiting 0 without running). The lesson has the same
shape both times: **a guard you have never watched fail is a guard you have
not got**, so every new one here was sabotaged and watched to fail.

---

## 3. Capture from Claude or Antigravity

### Where the "trigger detector and extractor" went

The architecture called for a capture pipeline: a trigger detector, an
extractor, a sensitivity classifier. Part B built a regex-and-lexicon version
of this against pasted transcripts, and four separate extraction-quality bugs
came out of it — duplicate candidates, choices that swallowed whole clauses,
`because` matched inside the wrong sentence, junk alternatives.

Over MCP, the model **is** the trigger detector and the extractor. It is
already in the conversation, with the full context, and it is far better at
"was this settled, and what were the alternatives" than a lexicon will ever
be. What it is not better at is being trusted.

So the split is: the model does the judgement, the server does the checking.
`skills/deciguard-capture/SKILL.md` tells the model when a decision has been
made (and when it has not — a plan is not a decision, a preference is a
memory), how to retain the turns, and how to quote them. Evidence verification
is what keeps that judgement honest, and the human signature is what makes it
a record.

Nothing about the design depends on the model being well-behaved. A model that
hallucinates a decision produces a draft a human rejects. A model that
fabricates a quote is refused by the server. A model that proposes an edge
creates nothing until somebody signs.

### The two-call shape

```
conversation_ingest(team_id, conversation_id, turns[{turn_index, speaker, text}])
    -> [{turn_index, turn_hash}]          # the server hashes; you cannot

decision_propose(team_id, title, choice, reasoning,
                 alternatives[], constraints[],
                 evidence[{quote, conversation_id, turn_index, turn_hash}],
                 tier, field_tiers{}, blast_radius,
                 links[{kind, decision_id}], supersedes_decision_id)
    -> {candidate_id, state: "proposed", evidence_verified: true}
```

Then a human: `decision_queue` → `decision_review` → `decision_sign`.

---

## 4. The store next door

### The governance claim had a hole in it, and this layer widened it

DeciGuard's result is a statement about `decisions`. `memories` sits beside it
under a different rule. Its RLS policy is membership, not role:

```sql
tenant_id = current_tenant
OR (visibility = 'team' AND team_id = ANY(current_user_active_team_ids()))
```

A `viewer` is a member. So a team-visible memory reaches a role whose decision
ceiling is `client`. The same sentence, in the two stores, has opposite
consequences — and both stores are writable by the same agent.

That was survivable while nothing pushed an agent toward the wrong one.
Section 3 added a decision-capture skill *next to* the existing
`mem-capture` skill, whose description read:

> Stores user **decisions**, facts, and notable conclusions… Triggers when the
> user expresses a **decision** ("we'll go with X", "decided to", "plan is to")

Two skills, both claiming decisions, and the ungoverned one is the simpler
call. The capture work would have made the leak *more* likely, not less.

### Three responses, in order of how much they matter

**The skills now have a boundary.** `mem-capture` hands decisions to
`deciguard-capture` and says why, in terms of what the reader loses rather
than as a style rule. `deciguard-capture` says never to write a decision to
memory as well. Both end with the same instruction: when unsure, treat it as a
decision — a draft a human rejects costs a turn, a disclosure nobody notices
costs more.

**`decision_memories` links the stores**, so provenance runs decision → the
turns it was extracted from → the memories that informed it. Links are
proposed by the agent and created by the signature, like the edges.

**`exposure_flag` records the mismatch at signing.** When a decision is signed
at `internal` or `restricted` and a memory linked as `records` is
team-visible, the governed record has an ungoverned copy and the signature
says so. The third flag beside authority and tier, and advisory for the same
reason — with one extra: the memory already exists, so refusing the signature
would remove the governed record and leave the loose one standing. Strictly
worse.

The review screen shows the verdict *before* the signature, recomputed live as
the reviewer moves the tier dropdown, because that is the only moment anyone
can still act on it. A warning that appears afterwards is an audit trail, not
a control.

An `scan_text` mode finds the undeclared case — the memory nobody cited —
using Postgres full-text search rather than embeddings. The gate performs no
model inference, and a cosine distance cannot be recomputed by hand from the
row the way lexical overlap can. It is offered to signers as a suggestion,
never as a verdict.

### A third disclosure rule

`read_graph` reports its withheld counts: "1 decision, 1 link". That is
defensible because it is an aggregate over a project — it says something
exists without saying what it touches.

`read_memory_decisions` cannot do the same. "This memory is governed by 1
decision you may not see" attaches the disclosure to a named object the reader
is already holding, and the object supplies the other half of the answer: a
customer reading a memory about the admin console would learn a restricted
decision exists *about the admin console*. So that read returns what is
visible and says nothing at all about the rest.

> **Aggregate withholding may be reported. Withholding attached to one
> identifiable object may not**, because the object is the other half of what
> was being hidden.

### Two things found on the way

**The two stores do not agree on who is in a project.** Decision visibility
resolves a role through `team_role_assignments`, against a catalog of seven
roles. Memory visibility resolves it through `current_user_active_team_ids()`,
which reads the older `team_members` table — whose CHECK permits exactly
`admin`, `member`, `viewer`. `customer`, `vendor` and `service-bot` cannot be
written to it at all, so their memory access is decided by a provisioning
detail rather than by a policy: no row and they see nothing, a row under some
other name and they see everything. An access model that cannot express a role
cannot deliberately deny it either, and neither store's tests would notice if
that changed.

**The tenant-scope linter caught the new reads**, correctly. They query
`memories` across tenants on purpose — the exposure check is about a memory
*somebody else* wrote, so a `tenant_id` filter would restrict it to the
signer's own memories and report a clean result while missing every exposure
that matters. `gate/memory_bridge.py` is added to the linter's existing
exemption list with that reasoning, following the precedent already there for
`get_batch.py`.

### What this does not fix

The memory store still has no tier. A memory nobody declared and the scan does
not surface is still an unguarded copy. Adding a tier column to `memories`
would be a large change to the sponsor's core table and would not cover what
is already written. What this layer provides is visibility of the gap, not
closure of it — and saying so plainly is better than a flag that implies the
problem is handled.

## What was added

| | |
|---|---|
| Migrations | `0047_…_capture_graph.py`, `0048_…_memory_bridge.py` |
| Tables | `conversation_turns`, `decision_constraints`, `decision_constraint_links`, `decision_memories`; `decision_candidates.links` / `.memory_ids`; `decisions.exposure_flag` |
| Modules | `capture/transcript.py`, `decisions/links.py`, `decisions/constraints.py`, `decisions/memories.py`, `gate/graph_read.py`, `gate/memory_bridge.py` |
| MCP tools | `conversation_ingest`, `decision_graph`, `decision_link`, `decision_queue`, `decision_memories` |
| Web | `/decisions`, `/decisions/[id]`, `/decisions/graph`, `/decisions/review` + `web/handlers/decisions.py` |
| Skill | `skills/deciguard-capture/SKILL.md`; `mem-capture` amended to hand decisions over |
| Demo | `scripts/seed_deciguard_demo.py` |

### One breaking change

Evidence verification is on by default, so the 27 existing governance tests —
which built spans by hashing a string they never stored — would all have
failed at propose time. They were brought up to the new contract (they now
retain the conversation first, as a real agent must) rather than the
verification being made opt-in. An invariant that holds only where somebody
remembered to ask for it is not an invariant.

`propose_candidate(..., require_verified_evidence=False)` exists for importing
historical decisions whose transcripts are gone. Those decisions are honest
about being uncheckable; they do not get to pretend otherwise by arriving
through the same door.

### The web has no second access path

Every endpoint in `web/handlers/decisions.py` builds a `ToolContext` from the
session cookie and calls the same MCP tool an agent would. There is no SQL in
that file, no role check, and no decision about what a viewer may see. A
second read path for the browser would be a second place to apply the tier
ceiling and therefore a second place to forget it — and the forgetting would
be invisible, because the screens would look right.

---

## Verification

Against real PostgreSQL 16, as `mem_app`, with RLS and table privileges live:

- **89 tests pass** — 34 existing governance, 18 capture/graph, 12 memory
  bridge, 10 unit, 3 architecture, 12 others touched.
- **Full suite on clean databases: no regressions.** Base 29 failed / 1355
  passed; with this layer 29 failed / 1395 passed — the *same* 29, and 40 more
  passing. (Run against a reused database the counts drift, because some of
  the pre-existing tests are not isolated; that is why the comparison was
  redone on fresh databases.)
- **Twelve sabotages, twelve failures.** Each guard was deleted and the tests
  watched to fail: the second endpoint join (I12), the constraints-field tier
  predicate, evidence verification (I11), the signer check on edges, cycle
  prevention, the exposure rule, the `records`/`informed_by` distinction, the
  restricted-only scoping of the flag, the reverse-read tier filter, the
  overlap scan's permission check, its query sanitisation, and the
  decision-visibility gate on provenance. Restored, all pass.
- **Two architecture lints caught real violations.** The gate-boundary test
  failed when `links.py` and `constraints.py` read the graph directly (fixed
  by moving those reads into the gate). The tenant-scope linter failed on the
  new cross-tenant memory reads (resolved via its existing exemption list,
  with the reasoning written down).
- **One vacuous test, found and fixed.** The first edge-leakage test passed
  with the SQL join deleted, because a pagination trim was covering for it.
- **The installer refuses rather than half-applying**; a reformatted anchor
  was simulated and it stopped with the file named.

### The demo, as each role sees it

```
ROLE                       DECISIONS  EDGES  CONSTR   WITHHELD
Priya (owner)                      4      3       3   nothing
Arjun (admin)                      4      3       3   nothing
Meera (member)                     3      2       2   1 decision; 1 edge
Dev (viewer)                       3      2       2   1 decision; 1 edge
Northwind Ltd (customer)           3      2       2   1 decision; 1 edge
```

The restricted decision ("cut the admin console from v1", which names a client
renewal date), its `INFORMED_BY` edge, and its `Northwind renewal in March`
constraint are all absent from the lower three payloads — not as a node, not
as an edge, not as a constraint, and not in the degree count of the budget
constraint, which reads 2 for an owner and 1 for a viewer.

The screens say so rather than hiding it: *"Withheld from your role: 1
decision · 1 link. This exists and is above your visibility tier — ask
someone with wider access rather than assuming it is absent."* A screen that
silently omits withheld fields teaches its reader that the decision had no
alternatives, when it had several. Partial is fine; misleading is not.

---

## Still open

- **Meaning search over decisions.** The index and the embedding pipeline both
  exist for memories; decisions do not use them yet.
- **Keycloak.** This runs on the sponsor's Cognito path.
- **Mindmap-to-decision graduation.** A settled mind-map should be able to
  become a decision candidate without re-stating it.
- **Constraint merging.** "Must run on-prem" and "cannot use the cloud" stay
  two nodes. Merging them is a judgement, and a judgement made automatically
  would silently fuse two governed records on a guess — so the normaliser
  deliberately only collapses whitespace and case.


---

# Addendum: work and discussion (invariant I13)

The graph recorded what was decided and lost two things that every reader
asks for next: *what happened because of it*, and *what people said about
it*. Both are now first-class, and both introduce the same risk, so they
share one rule.

## I13 — a derived row inherits the visibility of what it derives from

> A work item attached to a decision is visible only when that decision is.
> A comment on a decision is visible only when that decision is. The row's
> own tier can make it more restricted and never less.

This is I12 (an edge needs both endpoints visible) applied to the two new
kinds of thing that point at a decision, and it is not a theoretical concern.
Without it the leak is immediate: a client cannot see the restricted decision
to cut the admin console, but can see a task called *"Remove the admin
console nav entry"*, assigned to Meera, 60% done — and has learned the
decision anyway. **Structure around a secret is not neutral; it is a
description of the secret.**

Enforcement is a SQL join against the same visible set the decision row
filter produces (`gate/work.py`, `gate/discussion.py`), never a Python filter
applied afterwards, because the Python filter is the one that gets dropped in
a refactor and leaves no failing test behind. `tests/unit/test_gate_boundary.py`
now covers `work_items` and `decision_comments` alongside the graph tables, so
a task board that queried them directly would fail the build.

## Two honest percentages

A percentage computed over a filtered set is a *different number* from the
same percentage over the whole set. The project is 34% done; a customer who
can see the client-tier half of the work is looking at 47%.

Three options, two of them wrong:

* Show the true 34% to everyone. This leaks the size and shape of the hidden
  work — the denominator is a measurement of what they cannot see.
* Show 47% unlabelled. A lie with a progress bar around it, and the kind
  that gets quoted in a meeting.
* Show 47% **with its denominator** — "of 32 effort you can see" — and the
  withheld count beside it.

The third is what `ProgressBar` does, and `scope` is a required habit rather
than an optional prop: the number people repeat is the one under the bar, so
the caveat lives there and not in a paragraph at the top of the page that is
read once.

## Aggregate versus identifiable, again

The per-person breakdown needs an **internal** ceiling. Viewer, customer and
vendor get project totals and no named table. This is the disclosure rule the
memory bridge already follows, pointed at people instead of memories:
*aggregate withholding may be reported; withholding attached to one
identifiable object may not.* "Meera has eight open tasks" is a statement
about a named colleague, and an external role has no business reading the
team's internal workload even when every individual task in it is
client-visible.

The same rule explains an asymmetry that looks inconsistent and is not: the
decisions list says how many decisions were withheld in total, and a comment
thread says nothing about how many replies you are missing. A count attached
to one identifiable decision — *"3 replies you cannot see"* — tells the
client that this specific decision generated internal argument, which is
frequently the whole secret.

## One thread, two readings

The design question for client comments is not whether to allow them but what
a thread *is* when its readers have different ceilings. One tier for the
whole thread means either the client cannot see their own question or the
team has nowhere to answer candidly, and the discussion moves to email —
which is where it was before. Two threads means two things to keep in sync,
and the internal one inevitably contains the sentence the client was supposed
to see.

So: per-row tiers inside a single thread, with two constraints holding it
together. A comment inherits the decision's floor, because a comment on a
restricted decision would quote, paraphrase or merely imply it. A reply
inherits its parent's, because answers quote questions. Both are *raised*
rather than refused, and the response names the tier it ended up at — a
control that refuses without saying what would be accepted gets routed
around, and silently changing what someone asked for is only acceptable when
you then tell them.

Comments are append-only. There is no UPDATE or DELETE grant on
`decision_comments`, the same mechanism that makes `decisions` append-only in
0046. You cannot edit what you said about a decision any more than you can
edit the decision. Work items are deliberately *not* append-only — a task's
whole purpose is to move — because `work_items` is operational state the
governed record casts a shadow over, not part of the record itself.

## Authorship, split in two

The gate used to return `signed_by` as a bare UUID to internal readers and
nothing at all to clients. It now returns:

* `signer_role` to **everyone**, because "this was signed by the project
  owner" is what makes a decision mean anything to a client. A record of a
  commitment that will not say who had the authority to make it is not much
  of a record.
* `signed_by` and `proposed_by` only at **internal and above**. Which named
  employee argued for what is the team's own business, and a customer who can
  see that one person proposes everything the owner then signs has learned
  something about how the company works that nobody decided to tell them.

Names are resolved by `mem_mcp/directory.py`, which is deliberately *outside*
the gate. It is only ever handed ids the gate already disclosed, it reads no
decision content, and it has no search and no listing — so it cannot widen an
answer and cannot be driven to enumerate people. Putting it inside `gate/`
would mean the gate contained a function with no governance in it, which
makes the boundary harder to reason about, not easier.

## What is still open

Unchanged from the main document: the memory store has no tier, so an
undeclared memory remains an unguarded copy. Nothing here closes that.

New and worth stating: `work_items` carries a tier but no field tiers. A task
is small enough that the row is the right unit, but if descriptions grow into
the place where the reasoning lives, that assumption stops holding and the
column-level filter will need to reach these rows too.
