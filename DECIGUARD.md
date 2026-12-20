# DeciGuard layer on top of mem-mcp

This repository is the sponsor's **mem-mcp** (Apache 2.0, see `LICENSE`) with a governance
layer added: a decision workflow, a single Hard Gate for reads, authority that is versioned
over time, and decisions that are never edited. The sponsor's original code is unchanged
except for the two files and one list named below.

A team is a **project**. Roles are per project: the same person can be an admin in one
project and only a viewer in another.

## What was added

| Part | Where | What it does |
|---|---|---|
| Migration | `alembic/versions/0046_2026_10_07_deciguard_governance.py` | 7 tables, row-level security, append-only privileges |
| Workflow | `src/mem_mcp/workflow/` | Draft, Proposed, Under Review, Signed, Committed, Superseded |
| Authority | `src/mem_mcp/authority/` | Role to maximum blast radius, with start and end dates; advisory verdict |
| Evidence | `src/mem_mcp/capture/evidence.py` | Quote + conversation + turn index + turn hash; checkable later |
| Hard Gate | `src/mem_mcp/gate/` | The only reader of the decision graph: project check, then tier check, then log |
| Write path | `src/mem_mcp/decisions/` | Propose, review, reject, sign-and-commit (one transaction) |
| Tools | `src/mem_mcp/mcp/tools/decision_*.py`, `authority_set.py`, `project_status_*.py` | 8 new MCP tools |
| Tests | `tests/unit/test_deciguard_*.py`, `tests/unit/test_gate_boundary.py`, `tests/integration/test_deciguard_governance.py` | 76 tests |

Changed in the sponsor's code (and nothing else):
- `src/mem_mcp/auth/permissions.py`: four new permissions and their role mapping
- `src/mem_mcp/main.py`: registers the 8 new tools
- `tools/dump_schemas.py`: lists the new tool models; `docs/schemas/` regenerated (16 new files)

## Who may do what

| Role | Propose | Review / sign | Set authority and status | Reads decisions up to tier |
|---|---|---|---|---|
| owner, admin | yes | yes | yes | restricted |
| member | yes | no | no | internal |
| service-bot (agent) | yes | **never** | no | internal |
| viewer, customer, vendor | no | no | no | client |

Tiers, least to most restricted: `client`, `internal`, `restricted`. Each field of a decision
(title, choice, reasoning, alternatives, constraints, evidence) may be set above the
decision's own tier, never below it.

## The tools

| Tool | Purpose |
|---|---|
| `decision_propose` | Stage an unsigned draft. At least one evidence span is required |
| `decision_review` | Open a draft for review (may adjust tiers) or reject it |
| `decision_sign` | Sign. Writes decision + SUPERSEDE edge + ledger entry + candidate state in one transaction |
| `decision_get`, `decision_list` | Read through the Hard Gate. "Hidden" and "does not exist" look identical |
| `authority_set` | Close the open grant for a role and open a new one |
| `project_status_set` / `project_status_get` | "Is the project completed?" Viewers get Yes or No only |

## Invariants, and the test that enforces each

| Rule | Enforced by | Test |
|---|---|---|
| Only the Hard Gate reads the graph | Lint over all source files | `test_gate_boundary.py` |
| Commit is all-or-nothing | One transaction in `sign_and_commit` | `test_commit_is_all_or_nothing` (injected faults) |
| History is never edited or deleted | No UPDATE/DELETE privilege for `mem_app` | `test_database_refuses_to_edit_or_delete_history` |
| No leaks, no over-restriction | Tier filter in SQL and per field | `test_leakage_and_completeness_matrix` |
| Scope is enforced even for raw SQL | Row-level security | `test_row_level_security_backstops_scope` |
| Agents and contributors never sign | Permission matrix | `test_deciguard_permissions.py`, `test_contributor_and_agent_can_propose_but_never_sign` |
| Authority is judged as of signing time | `authority_grants` with `valid_from` / `valid_to` | `test_authority_is_time_versioned_and_advisory` |

Authority and tier mismatches raise **advisory flags** stored with the decision. They never
block a signature.

## Running the tests

With the sponsor's helper (needs Docker and Poetry):

    ./scripts/test-db.sh up
    poetry run pytest tests/unit/test_deciguard_pure.py tests/unit/test_gate_boundary.py \
        tests/unit/test_deciguard_permissions.py
    ./scripts/test-db.sh test        # includes tests/integration/test_deciguard_governance.py

The integration tests switch to the `mem_app` role (`SET ROLE mem_app`), so row-level
security and table privileges are real.

How this was verified: on PostgreSQL 16 with pgvector, built with the same steps as the
helper (extension, `mem_app` role, `alembic upgrade head`). Docker was not available, so the
helper script itself was not run. The sponsor's full suite has 18 failures and 16 errors
both before and after these changes (same tests); this layer adds 76 passing tests and no
new failures.

## A trap worth knowing

Production runs `ALTER DEFAULT PRIVILEGES ... GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES
TO mem_app`. That would silently give the app UPDATE and DELETE on the new tables. Migration
0046 explicitly `REVOKE`s them on the append-only tables.

## Not done yet

- Capture pipeline (trigger detector, extraction, sensitivity classifier); decisions are
  proposed through the tools for now
- Meaning search over decisions
- Login is still the sponsor's AWS Cognito setup, not Keycloak
- Agent delegation beyond the `service-bot` role; mindmap-to-decision graduation; web screens
- Members of a project through a nested team are resolved by their direct role only. If they
  have none, they get no access (fail closed)
- The sponsor's `memory_update` / `memory_delete` do not touch DeciGuard decisions, which live
  in their own tables
