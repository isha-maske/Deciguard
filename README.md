# DeciGuard

Decision capture with **write-time binding** and a **single deterministic read gate**.

> **The claim.** Authorship, authority, scope and visibility bind atomically to a
> decision at write time, and every read — by a human or by an agent — passes
> through one deterministic gate.

Final-year capstone · Isha Maske, Manasi Patil, Shubhra Jadhav · Sponsor: Dheemantech
Guide: Dr. M. P. Atre · Prof. R. H. Mule

---

## Quick start

```bash
cp .env.example .env
docker compose up --build
curl http://localhost:8080/health
```

Working on the code without Docker:

```bash
poetry install
poetry run uvicorn deciguard.main:app --reload --port 8080
make check          # lint, types, architecture contracts, tests
```

## Layout

The package mirrors the five planes of Architecture v3.0. **Dependencies point
downward only**, and `.importlinter` enforces that in CI.

| Package | Plane | Responsibility |
|---|---|---|
| `web/` | 4 | Interface. Holds **no** access logic |
| `gate/` | 3 | Governance & projection. **The only read path** |
| `core/` | 2 | Decision graph, ledger, authority. One transaction |
| `capture/` | 1 | Proposes candidates. **Never commits** |
| `identity/` | 0 | Identity, scope and authority registries |

## Architectural invariants

These are tests, not documentation. `make arch` runs them; so does CI.

| # | Invariant | Enforced by |
|---|---|---|
| I1 | The Hard Gate is the only module that reads the decision graph | `.importlinter` contract `single-read-path` |
| I2 | Capture holds no write or read interface to the graph | `.importlinter` contract `capture-cannot-commit` |
| I4 | Graph write, ledger append and authority evaluation in one transaction | Single Postgres instance + fault-injection test *(Step 2)* |
| I5 | Decisions are append-only; corrections supersede | No `UPDATE`/`DELETE` grants in the schema *(Step 2)* |

## Build steps

Rebuilt from scratch; the sponsor's `mem-mcp` is a reference to read, not a
source to copy.

- [x] **Step 1** — project skeleton, health endpoint, one passing test, CI green
- [ ] **Step 2** — database tables via Alembic, three DB roles, append-only grants
- [ ] **Step 3** — core memory functions (no AI, no login)
- [ ] **Step 4** — expose the functions as an MCP server
- [ ] **Step 5** — login with Keycloak
- [ ] **Step 6** — scope isolation: RLS *and* an explicit predicate in every query
- [ ] **Step 7** — meaning-based search, filtered before ranked
- [ ] **Step 8** — versioning, supersession, teams and roles

## Provenance

Written from scratch against DeciGuard's own architecture. The sponsor's
`mem-mcp` informed toolchain choices and was read for patterns; no code was
copied. Differences in approach are recorded as decisions in the project log.
