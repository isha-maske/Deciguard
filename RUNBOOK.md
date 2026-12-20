# Running DeciGuard, and capturing a decision from a real conversation

Two halves. **Part 1** gets the server up. **Part 2** connects an AI client to
it so a chat turns into a signed decision.

Everything in Part 1 was run end to end while writing this; the commands are
copied from a session that worked, not from the config files. Part 2 is marked
where it could not be verified here (no Docker daemon, no browser, no account
in this sandbox) — those steps are flagged inline rather than left to look
equally tested.

---

# Part 1 — get the server running

## Option A: Docker (what the sponsor supports, and what you want for Part 2)

```bash
cd deciguard-mem-improved
cp .env.example .env          # the defaults are fine for local use
docker compose up --build
```

That brings up Postgres+pgvector, the migrations, the API on `:8080`, the web
app on `:8081`, a **cognito-local** sidecar on `:9229`, Ollama, and Caddy on
`:80`. No AWS account is needed (`MEM_MCP_SKIP_SSM=1` is already in
`.env.example`).

**Take Option A if you can.** `cognito-local` is what makes the OAuth sign-in
work, and without it no AI client can authenticate to `/mcp`. Part 2 depends
on it.

Migration 0048 runs automatically as part of `docker compose up`. To check:

```bash
docker compose exec postgres psql -U postgres -d mem_mcp \
  -c "SELECT version_num FROM alembic_version;"
# expect: 0048_deciguard_memory_bridge
```

## Option B: no Docker

Useful if Docker Desktop is heavy on your laptop. You get the API, the web app
and every test — but **no cognito-local**, so AI clients cannot sign in and
Part 2 will not work. Good for running the tests and the demo; not for the
live capture flow.

```bash
# 1. Postgres 16 with pgvector, a database, and the two roles
createdb deciguard
psql -d deciguard -c "CREATE EXTENSION IF NOT EXISTS vector;
                      CREATE EXTENSION IF NOT EXISTS pgcrypto;
                      CREATE ROLE mem_app LOGIN PASSWORD 'apppass';"

# 2. Dependencies
poetry install     # or: pip install asyncpg alembic sqlalchemy 'psycopg[binary]' \
                   #     fastapi uvicorn structlog 'pydantic[email]' pydantic-settings \
                   #     python-jose httpx tenacity boto3 pyotp

# 3. Migrations
export MEM_MCP_DB_MAINT_DSN="postgresql+psycopg://postgres@localhost:5432/deciguard"
alembic upgrade head          # ends at 0048_deciguard_memory_bridge

# 4. The API
export MEM_MCP_SKIP_SSM=1 MEM_MCP_REGION=ap-south-1
export MEM_MCP_DB_DSN="postgresql://mem_app:apppass@localhost:5432/deciguard"
export MEM_MCP_DB_MAINT_DSN="postgresql+psycopg://postgres@localhost:5432/deciguard"  # yes, again
export MEM_MCP_COGNITO_USER_POOL_ID=local_memmcp MEM_MCP_COGNITO_DOMAIN=localhost:9229
export MEM_MCP_WEB_CLIENT_ID=memsys-local-client MEM_MCP_WEB_CLIENT_SECRET=local-dev-no-secret
export MEM_MCP_RESOURCE_URL=http://localhost:8080 MEM_MCP_WEB_URL=http://localhost:8081
export MEM_MCP_WEB_SESSION_SECRET=$(openssl rand -hex 16)
export MEM_MCP_LINK_STATE_SECRET=$(openssl rand -hex 16)
export MEM_MCP_INTERNAL_LAMBDA_SECRET=x MEM_MCP_SES_FROM=noreply@example.com
export MEM_MCP_BACKUP_BUCKET=none MEM_MCP_BACKUP_GPG_PASSPHRASE=x
export MEM_MCP_EMBEDDINGS_PROVIDER=ollama MEM_MCP_OLLAMA_URL=http://localhost:11434
uvicorn mem_mcp.main:app --port 8080

# 5. The web app, in another terminal
cd web && npm install && MEM_MCP_API_URL=http://localhost:8080 npm run dev   # :8081
```

Two things that will stop you, both hit while writing this:

* The app **requires** an embeddings provider even though decisions never use
  one. Set `MEM_MCP_EMBEDDINGS_PROVIDER=ollama` and a URL; nothing has to be
  listening on it — embedding failures are tolerated at write time.
* `MEM_MCP_BACKUP_GPG_PASSPHRASE` and `MEM_MCP_BACKUP_BUCKET` are required at
  startup. Any value will do locally.
* `MEM_MCP_DB_MAINT_DSN` is required by the **API**, not only by Alembic. It is
  easy to export it for the migration, see that succeed, and then watch the API
  refuse to start — which is exactly what happened the first time these steps
  were run back as written.
* `mem_app` needs `GRANT USAGE ON SCHEMA public` if your Postgres does not
  grant it by default.

Check it came up:

```bash
curl -s localhost:8080/healthz                       # 200
curl -s localhost:8080/skills | python3 -m json.tool # lists 5 skills
```

## Confirm the layer is actually installed

```bash
pytest tests/unit/test_transcript_and_links.py \
       tests/integration/test_capture_and_graph.py \
       tests/integration/test_memory_bridge.py \
       tests/integration/test_deciguard_governance.py \
       tests/unit/test_gate_boundary.py -q
# 91 passed
```

(The integration tests need `MEM_MCP_TEST_DSN` pointing at the same database.)

## See it with data in it

```bash
MEM_MCP_TEST_DSN="postgresql://postgres@localhost:5432/deciguard" \
  python scripts/seed_deciguard_demo.py --keep
```

Prints the project id and the same graph as each of five roles sees it. Then
open `http://localhost:8081/decisions?team_id=<id>` — list, graph, review
queue. Drop `--keep` to clean up after.

---

# Part 2 — have the conversation

## What has to be true first

1. The server is up **via Option A**, so `cognito-local` is running.
2. You have signed in once at `http://localhost:8081` (or
   `https://memapp.dheemantech.in` for the deployed instance). The first
   sign-in creates your tenant — nothing works before it.
3. You are in a **project** (a team) with a role that may propose: `owner`,
   `admin`, `member` or `service-bot`. A `viewer` cannot propose.

## Connect the client

The MCP endpoint is `http://localhost:8080/mcp` locally, or
`https://memsys.dheemantech.in/mcp` for the deployed instance.

**Claude Code** — the path I would use:

```bash
claude mcp add --transport http deciguard http://localhost:8080/mcp
```

It will open a browser for the OAuth sign-in. Then install the skill:

```bash
claude skill install http://localhost:8080/skills/deciguard-capture
claude skill install http://localhost:8080/skills/mem-capture
```

If `claude skill install` does not take a URL in your version, copy the file
instead — this always works:

```bash
mkdir -p ~/.claude/skills/deciguard-capture
curl -s http://localhost:8080/skills/deciguard-capture \
  > ~/.claude/skills/deciguard-capture/SKILL.md
```

> *Not verified here.* This sandbox has no Docker daemon, no browser and no
> account, so the OAuth handshake could not be exercised. What **was** checked:
> `/mcp` is live and answers an unauthenticated call with a proper `401` plus
> the `WWW-Authenticate` discovery header an MCP client needs to begin, all ten
> tools are registered and advertised with the right scopes, and
> `/skills/deciguard-capture` now serves the file.

**Claude Desktop** — Settings → Connectors → add a custom connector, and give
it the `/mcp` URL. Same OAuth sign-in in a browser window.

**Claude.ai in a browser** — needs a public HTTPS URL, so either use the
deployed `https://memsys.dheemantech.in/mcp`, or expose your local server with
`cloudflared tunnel --url http://localhost:8080` and use the URL it prints.
Claude.ai does not install skill files: paste the body of
`skills/deciguard-capture/SKILL.md` into the project's custom instructions
instead. The existing `/skills` page already does this for the memory skills.

**Antigravity, Cursor, Windsurf, any other MCP client** — add the server to
that client's MCP config. None of them understand Claude skill files, so paste
the body of `SKILL.md` into whatever the client calls rules or system
instructions. The skill is plain markdown with no Claude-specific syntax; it
reads as instructions to any model.

## Then just talk

Nothing special. Have the conversation you were going to have:

> **You:** We need to pick a vector store. Pinecone is the obvious managed
> option but the client won't accept anything hosted outside their own
> infrastructure, and Weaviate self-hosted is another box to run. Let's go with
> Postgres and pgvector — we already run Postgres for everything else.

Claude should then, on its own:

1. call `conversation_ingest` with those turns **verbatim** (it cannot compute
   a SHA-256; the server hashes the text and hands back the hashes);
2. call `decision_propose` with the choice, the alternatives (`Pinecone`,
   `Weaviate`), the constraints (the client's self-hosting requirement), the
   reasoning, and a quote from your own words as evidence;
3. tell you it is a **draft awaiting review**, with the candidate id.

If it does not fire, say "record that decision" — the skill triggers on that
explicitly. If it fires on something that was not settled, that is the skill
being cautious, and rejecting the draft costs one click.

**Nothing is a record yet.** Capture proposes; it never commits.

## Sign it

Open `http://localhost:8081/decisions/review?team_id=<your project id>`.

You will see the draft with the evidence quotes beside the extracted claims —
check the claims against the quotes, that is the job. Pick a visibility tier,
press **Open for review**, then **Sign and commit**. Two clicks on purpose:
reviewing and committing should not be the same gesture.

Lowering the tier below what was proposed is allowed and is flagged on the
record. If a team-visible memory already states the same decision, a red
warning appears **before** you sign, because that is the only moment it is
still actionable.

Then it is in the graph: `http://localhost:8081/decisions/graph?team_id=<id>`.

## Checking it worked without the UI

```bash
psql -d deciguard -c "SELECT title, tier, exposure_flag, signed_at FROM decisions ORDER BY signed_at DESC LIMIT 5;"
psql -d deciguard -c "SELECT conversation_id, turn_index, left(text,60) FROM conversation_turns ORDER BY captured_at DESC LIMIT 5;"
```

The second one is the retained transcript every evidence quote is checked
against.

---

# If something does not work

**Claude writes a memory instead of proposing a decision.** `mem-capture` used
to claim decisions in its own description and would often win. This release
rewrites it to hand them over. Make sure you installed the updated one, not
the version already on the deployed server.

**`decision_propose` fails with `unverified_evidence`.** Working as intended:
the quote is not in the retained turn, character for character. The reply says
which span and why. `quote_not_in_turn` almost always means the model
paraphrased. Ask it to re-read the turn and quote it exactly.

**`decision_propose` fails with `not_retained`.** `conversation_ingest` was not
called first, or used a different `conversation_id`.

**401 from `/mcp`.** Not signed in, or `cognito-local` is not running — check
`docker compose ps`.

**`project not found`.** You are not a member of that team, or the `team_id` is
wrong. A project you are not in and a project that does not exist give the same
answer deliberately.

**A viewer sees fewer decisions than you do.** That is the whole system
working. The screens say what was withheld rather than hiding it.

---

# One thing to report upstream

`docs/INVITE.md` and the `/skills` page have told every beta user to run

```
claude skill install https://memapp.dheemantech.in/skills/mem-capture
```

and nothing has ever served that path — Caddy routes `/skills/*` to the API,
and the API had no handler, so every user following the invite got a 404 at
step 2 of onboarding. `src/mem_mcp/web/handlers/skill_files.py` in this
release fixes it for all five skills. Worth mentioning to Dheemantech
separately from the DeciGuard work, since it affects the existing beta.
