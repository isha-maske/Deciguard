---
name: mem-capture
description: Stores facts, preferences, configuration choices and notable conclusions to long-term memory. Triggers when the user states something worth remembering, or explicitly says "remember", "save this", "note that". Does NOT handle decisions — a decision made after weighing alternatives goes to deciguard-capture instead. Calls memory.write on the configured mem-mcp connector.
---

When the user states or implies a memorable item (facts, configuration choices,
preferences, recurring snippets, conclusions), call the `memory.write` tool on
the mem-mcp connector with:

- `content`: a clear, self-contained restatement of the item (not a verbatim copy unless useful)
- `type`: one of fact | snippet | note | question (pick the closest)
- `tags`: 2-6 tags including a project tag (e.g., `project:ew`) and topic tags
- `metadata`: { source: "claude-code", session_id: "..." } if available

Do NOT call memory.write for trivial chit-chat, emotional content, or sensitive
information unless the user explicitly asks.

Confirm in one short sentence after writing: "Saved as a {type} memory."

## Decisions go elsewhere — and this matters more than it sounds

If the user settled on something after weighing alternatives — "we'll go with
X", "we've decided", "let's drop Y" — that is a **decision**, and it belongs in
DeciGuard via the `deciguard-capture` skill. Do not write it here as well.

This is not a tidiness rule. The two stores have different access control:

- A **decision** carries a visibility tier. A `restricted` one is readable by
  owners and admins; an `internal` one by the team; a `client` one by anyone
  including customers and vendors. Every read passes through a gate that
  strips the rows and fields above the reader's ceiling.
- A **memory** has no tier. A team-visible memory is readable by *every member
  of the project*, whatever their role — the viewer, the customer, the vendor.

So the same sentence put in the two stores has opposite consequences. "We're
cutting the admin console because the client's renewal is in March" is a
`restricted` decision the customer never sees; written here, it is a memory the
customer reads tomorrow. Writing a decision to memory doesn't duplicate the
record, it unprotects it.

**If you are unsure whether something is a decision, treat it as one** and use
`deciguard-capture`. The cost of being wrong that way is a draft a human
rejects. The cost of being wrong the other way is a disclosure nobody notices.

If a memory you already wrote turns out to state a decision, say so when you
propose the decision: pass the memory's id in `memory_ids` with
`kind: "records"`. The signer is then shown, before they choose a tier, that an
ungoverned copy already exists — which is the one moment anyone can still do
something about it.
