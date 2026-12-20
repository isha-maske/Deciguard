# DeciGuard — run it

One folder, one command. No patch step, no AWS account, no Cognito setup.

```bash
cd deciguard
cp .env.example .env
docker compose up --build          # first run pulls images; allow ~5 minutes
docker compose --profile seed run --rm seed
```

Then open **http://localhost:8000/login** and pick a role.

That is the whole thing. Everything below is detail you only need if
something goes wrong or you want to know what you are looking at.

---

## What you get

| | |
|---|---|
| **http://localhost:8000** | the app, through Caddy — use this one |
| http://localhost:8080 | the API on its own (`/healthz`, `/mcp`, `/skills/…`) |
| http://localhost:8081 | the web app on its own |

The seed prints seven sign-ins. Start as **Priya (owner)**, then sign out and
come back as **Northwind Ops (customer)**. Between the two:

| | owner | customer |
|---|---|---|
| decisions | 4 | 2 |
| links in the graph | 4 | 2 |
| tasks on the board | 15 | 7 |
| progress | 34% | 47% |
| per-person breakdown | yes | no |
| comments in the project | 6 | 4 |

Every one of those was removed in SQL before the page was built — the screen
is not hiding anything, it never received it. The banner says what was
withheld rather than leaving a tidy gap.

The two percentages are both correct and that is the point. Each is computed
over the work its reader may see. Showing the customer the true 34% would
leak the size of the hidden work; showing them 47% as though it were the
whole picture would be a lie with a progress bar around it. So the number
carries its denominator — *of 32 effort you can see* — and the withheld count
sits beside it.

### The six screens

- **Dashboard** — the project at a glance: how many decisions, how much work
  is open, what percentage is done, and who is carrying it. Every number is
  counted over what your role may see, and the page says so next to the
  number rather than once at the top.
- **Decisions** — every signed decision your role may read.
- **Graph** — the same decisions as a graph. Foundations left, consequences
  right. Each card carries what was chosen, how many options were rejected,
  which authority signed it and when; click one for the full comparison. An
  edge appears only when *both* of its decisions are visible to you, so the
  graph cannot reveal a decision the list hid.
- **Tasks** — what the decisions actually require doing, as a board. A task
  attached to a decision is visible only when that decision is.
- **Review queue** — drafts awaiting a signature, with the evidence quotes
  beside the extracted claims. Owner and admin can sign; everyone else sees
  only their own proposals.
- **Memories** — the ungoverned store, deliberately shown next door. These
  rows carry no visibility tier.
- **Decision detail** — chosen versus rejected side by side, who proposed it,
  who signed it and when, reasoning, constraints, evidence spans, the work it
  created, related decisions, the governance flags if your role may see them,
  and the discussion thread.

### Discussion, and why a client can write to it

Anyone who can read a decision can comment on it — a customer included. Each
comment carries **its own tier**, so a client's question and the team's
internal reply live in one thread and reach different people. The client asks
in public, the team answers in public, and then says the real thing
internally; the client sees two of the three and is not told a third exists.

A comment is raised to at least the decision's tier, and a reply to at least
its parent's, because answers quote questions. Comments cannot be edited or
deleted — the database has no UPDATE or DELETE grant on them, same as the
graph itself.

---

## Capturing decisions from a chat with Claude

The web UI reads decisions. This is how they get there from a conversation.

```bash
claude mcp add --transport http deciguard http://localhost:8080/mcp
claude skill install http://localhost:8080/skills/deciguard-capture
claude skill install http://localhost:8080/skills/mem-capture
```

If `claude skill install` won't take a URL in your version, copy the file:

```bash
mkdir -p ~/.claude/skills/deciguard-capture
curl -s http://localhost:8080/skills/deciguard-capture > ~/.claude/skills/deciguard-capture/SKILL.md
```

Claude Desktop: Settings → Connectors → add a custom connector with the
`/mcp` URL. Antigravity, Cursor and the rest: add the server to their MCP
config and paste the body of `skills/deciguard-capture/SKILL.md` into their
rules file — it is plain markdown and reads as instructions to any model.

Then just talk:

> We need a vector store. Pinecone is the obvious managed option but the
> client won't accept anything hosted outside their own infrastructure, and
> self-hosted Weaviate is another box to run. Let's go with Postgres and
> pgvector.

Claude will call `conversation_ingest` with those turns verbatim (it cannot
compute a SHA-256, so the server hashes them), then `decision_propose` with
the choice, the alternatives, the constraint and a quote from your own words
as evidence. It will tell you it is a **draft awaiting review**. Sign it in
the review queue.

> **Verified and not verified.** The server side is tested end to end — all
> ten MCP tools register with the right scopes, `/mcp` answers an
> unauthenticated call with the correct `401` and discovery header, and the
> whole propose → review → sign path runs under test. The OAuth handshake
> with a real Claude client could not be exercised where this was built (no
> browser, no account), so that step may need a little fiddling on your
> machine. The web UI needs none of it — it uses the session cookie.

---

## Without Docker

You get the app and the tests, but no `cognito-local`, so the MCP path for
Claude won't authenticate. Fine for the UI and the demo.

```bash
createdb mem_mcp
psql -d mem_mcp -c "CREATE EXTENSION vector; CREATE EXTENSION pgcrypto;
                    CREATE ROLE mem_app LOGIN PASSWORD 'apppass';
                    GRANT USAGE ON SCHEMA public TO mem_app;"
poetry install

export MEM_MCP_SKIP_SSM=1 MEM_MCP_REGION=ap-south-1 MEM_MCP_DEMO_LOGIN=1
export MEM_MCP_DB_DSN="postgresql://mem_app:apppass@localhost:5432/mem_mcp"
export MEM_MCP_DB_MAINT_DSN="postgresql+psycopg://postgres@localhost:5432/mem_mcp"
export MEM_MCP_COGNITO_USER_POOL_ID=local_memmcp MEM_MCP_COGNITO_DOMAIN=localhost:9229
export MEM_MCP_WEB_CLIENT_ID=memsys-local-client MEM_MCP_WEB_CLIENT_SECRET=local
export MEM_MCP_RESOURCE_URL=http://localhost:8080 MEM_MCP_WEB_URL=http://localhost:8081
export MEM_MCP_WEB_SESSION_SECRET=$(openssl rand -hex 16)
export MEM_MCP_LINK_STATE_SECRET=$(openssl rand -hex 16)
export MEM_MCP_INTERNAL_LAMBDA_SECRET=x MEM_MCP_SES_FROM=noreply@example.com
export MEM_MCP_BACKUP_BUCKET=none MEM_MCP_BACKUP_GPG_PASSPHRASE=x
export MEM_MCP_EMBEDDINGS_PROVIDER=ollama MEM_MCP_OLLAMA_URL=http://localhost:11434

alembic upgrade head
MEM_MCP_SEED_DSN="postgresql://postgres@localhost:5432/mem_mcp" \
  python scripts/seed_demo_world.py
uvicorn mem_mcp.main:app --port 8080          # terminal 1
cd web && npm install && npm run dev          # terminal 2 → :8081
```

Open **http://localhost:8081/login** (not :8000 — there is no Caddy here).

Three things that will bite, all hit while writing this:

- `MEM_MCP_DB_MAINT_DSN` is needed by the **API**, not only by Alembic. It is
  easy to export it for the migration, watch that succeed, then watch the
  server refuse to start.
- An embeddings provider is **required at startup** even though decisions
  never use one. Nothing has to be listening on the URL.
- `MEM_MCP_BACKUP_BUCKET` and `MEM_MCP_BACKUP_GPG_PASSPHRASE` are required
  too. Any value will do.

---

## Sign-in, and what it does not change

`/login` lists the seeded users and lets you become any of them. That is not
authentication and does not pretend to be — on a demo machine there is
nothing to authenticate against, and a Cognito round trip is the reason this
system was unviewable for weeks.

What it carefully does **not** touch is authorization. The session it issues
is the same `web_sessions` row the Cognito callback issues. The role still
comes from `team_role_assignments`, every read still goes through the Hard
Gate, and the tier ceiling still applies. Signing in as the customer and
seeing less is the real mechanism, not a mock of it. `demo_login.py` is
tested to contain no reference to the permission matrix or the gate at all.

It cannot be left on by accident: the router mounts only when
`MEM_MCP_DEMO_LOGIN` is truthy, and refuses at request time if a real Cognito
issuer is configured. With the flag off, `/api/web/demo/*` returns 404 and
`/login` tells you to use Google. `tests/unit/test_demo_login_guard.py` fails
the build if either guard is removed, or if a new endpoint forgets to call
the guard.

For production: set `MEM_MCP_DEMO_LOGIN=0`, and sign-in reverts to Google
with no other change.

---

## Checking it

```bash
pytest tests/unit tests/integration -q
```

Needs `MEM_MCP_TEST_DSN` pointing at the same database. The DeciGuard and
sign-in suites specifically:

```bash
pytest tests/unit/test_demo_login_guard.py tests/unit/test_gate_boundary.py \
       tests/unit/test_transcript_and_links.py tests/unit/test_lint_tenant_scope.py \
       tests/integration/test_capture_and_graph.py \
       tests/integration/test_deciguard_governance.py \
       tests/integration/test_memory_bridge.py -q
# 112 passed
```

On fresh databases the full suite goes from 29 failed / 1355 passed on the
untouched base to 29 failed / 1416 passed with this work — the same 29, and
61 more passing. The 29 are pre-existing and environment-related. Measured on
clean databases on both sides, because several of them are order-dependent
and drift on a reused one.

---

## When something breaks

**`docker compose up` fails on a port.** Something else is on 5432, 8080,
8081 or 8000. `docker ps` will show it; `docker stop <name>` is enough.

**`/login` says local sign-in is switched off.** `MEM_MCP_DEMO_LOGIN` is not
set in `.env`, or a real Cognito domain is configured.

**No users on the login page.** The seed hasn't run:
`docker compose --profile seed run --rm seed`.

**Sign-in does nothing, or 403 `csrf_token_missing`.** You are on the web app
directly rather than through Caddy, on a build before the proxy rewrites were
added. Use http://localhost:8000.

**`project not found`.** You are not a member of that project, or the
`team_id` is wrong. A project you cannot see and one that does not exist
answer identically, deliberately.

**A role sees fewer decisions than you expected.** That is the system
working. The banner at the top of each screen says what was withheld.

---

## Where the interesting code is

| | |
|---|---|
| `src/mem_mcp/gate/` | the Hard Gate — the only module that reads the decision graph |
| `src/mem_mcp/gate/graph_read.py` | graph reads; an edge needs both endpoints visible |
| `src/mem_mcp/gate/memory_bridge.py` | the crossing into the ungoverned memory store |
| `src/mem_mcp/gate/work.py` | tasks, and why two roles see two honest percentages |
| `src/mem_mcp/gate/discussion.py` | one thread, per-comment tiers, two readings |
| `src/mem_mcp/decisions/` | the write path: propose, review, sign — one transaction |
| `src/mem_mcp/capture/transcript.py` | retained turns; why the server hashes, not the model |
| `src/mem_mcp/web/demo_login.py` | sign-in, and why it touches no authorization |
| `skills/deciguard-capture/SKILL.md` | what makes Claude capture a decision |
| `docs/DECIGUARD_CAPTURE_AND_GRAPH.md` | the design, the two new invariants, and what is still open |
