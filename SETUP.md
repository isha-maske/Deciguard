# Step 0 + Step 1 — getting the repo running

Follow in order. Everything here is a command you run; nothing needs editing
except `.env`.

---

## Step 0 — create the GitHub repository

**0.1 One person creates it.** Either on github.com (New repository → name
`deciguard`, Private, no README/.gitignore — the scaffold supplies them), or
from the terminal:

```bash
gh repo create <your-org-or-user>/deciguard --private --description "DeciGuard — decision capture with write-time binding and a single read gate"
```

**0.2 Add the other two as collaborators** with *Write* access:
Settings → Collaborators and teams → Add people.

**0.3 Protect `main`.** Settings → Branches → Add branch ruleset →
target `main`, and enable:

- Require a pull request before merging (1 approval)
- Require status checks to pass → select **check** (appears after CI runs once)
- Block force pushes

This is not bureaucracy. The architectural contracts only protect the
architecture if they cannot be bypassed by pushing straight to `main`.

**0.4 Push the scaffold.**

```bash
cd deciguard            # the unzipped scaffold
git init
git add .
git commit -m "Step 1: project skeleton, health endpoint, architecture contracts in CI"
git branch -M main
git remote add origin git@github.com:<your-org-or-user>/deciguard.git
git push -u origin main
```

**0.5 Everyone else clones.**

```bash
git clone git@github.com:<your-org-or-user>/deciguard.git
cd deciguard
cp .env.example .env
```

**0.6 Turn on transcript retention today.** See `transcripts/README.md`.
These become the labelled corpus for the capture-quality evaluation and they
cannot be recovered later.

---

## Step 1 — run it

**Prerequisites:** Python 3.12, Docker Desktop, Git, and Poetry
(`pipx install poetry==1.8.4`).

### With Docker (what the "done when" criterion tests)

```bash
cp .env.example .env
docker compose up --build
```

Then, in another terminal:

```bash
curl http://localhost:8080/health
# {"status":"ok","service":"deciguard","version":"0.1.0","env":"local"}
```

Postgres is published on **5433**, not 5432, so it will not collide with a
Postgres already installed on anyone's laptop.

### Without Docker, for day-to-day work

```bash
poetry install
poetry run uvicorn deciguard.main:app --reload --port 8080
```

### The commands you will use constantly

```bash
make check     # lint + format + types + architecture contracts + tests
make test      # tests only
make fmt       # auto-format and auto-fix
make arch      # just the architecture contracts
make up        # docker compose up, detached
make down
```

---

## Step 1 exit criteria

Tick all five before starting Step 2:

- [ ] `docker compose up --build` starts Postgres and the API
- [ ] `curl http://localhost:8080/health` returns `status: ok`
- [ ] `make check` passes on all three laptops
- [ ] CI is green on `main`, and the `check` status is required on PRs
- [ ] Everyone can run the stack from a fresh clone using this file alone

---

## Verify the architecture test can actually fail

Do this once, now, as a team. A test that cannot fail is not a test.

```bash
echo "from deciguard.core import graph  # noqa" > src/deciguard/web/violation.py
make test        # EXPECT: test_import_contracts_hold FAILS
rm src/deciguard/web/violation.py
make test        # back to green
```

You should see:

```
deciguard.web is not allowed to import deciguard.core.graph:
-   deciguard.web.violation -> deciguard.core.graph (l.1)
```

That is invariant **I1** — the Hard Gate is the only module that reads the
decision graph — enforced by a linter instead of by code review, from the
first commit rather than after the first violation.

---

## What Step 1 deliberately does not have

No database tables, no login, no memory functions, no AI. Step 1 exists so
that every later step has a base that is known to work, and so the
architectural contracts are green before there is any architecture to break.
