"""The invariants, as tests.

Each test here corresponds to a row in the Architecture v3.0 invariant table.
They assert that PostgreSQL *refuses* the operation — not that our code avoids
it. "We never call update" is a convention; "the role has no UPDATE privilege"
is a property of the database, and that is the difference these tests measure.
"""

from __future__ import annotations

import asyncpg
import pytest

pytestmark = pytest.mark.db


async def _seed_minimal(conn: asyncpg.Connection) -> None:
    await conn.execute(
        "INSERT INTO principals VALUES ('P_T','sub-t','Test Principal',NULL,TRUE,now())"
    )
    await conn.execute("INSERT INTO projects VALUES ('PR_T','Test Project',TRUE,now())")
    seq = await conn.fetchval(
        """
        INSERT INTO ledger (record_id,payload,principal_id,prev_hash,this_hash)
        VALUES ('D_T','{}','P_T','genesis','h-test') RETURNING seq
        """
    )
    await conn.execute(
        """
        INSERT INTO decisions (decision_id,project_id,agent_id,session_id,signed_by,
                               signed_at,base_tier,statement,chosen_option,rationale,
                               blast_radius_declared,blast_radius_proposed,ledger_seq)
        VALUES ('D_T','PR_T',NULL,'S_T','P_T',now(),2,'A test decision','option A',
                'because the test needs one','module','module',$1)
        """,
        seq,
    )
    await conn.execute(
        """
        INSERT INTO field_sensitivity VALUES
            ('D_T','statement',2,2,'human'),
            ('D_T','chosen_option',2,2,'model'),
            ('D_T','rationale',3,3,'model')
        """
    )


# ---------------------------------------------------------------- I5
async def test_i5_commit_role_cannot_update_decisions(conn: asyncpg.Connection) -> None:
    await _seed_minimal(conn)
    await conn.execute("SET LOCAL ROLE deciguard_commit")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("UPDATE decisions SET statement = 'tampered'")


async def test_i5_commit_role_cannot_delete_decisions(conn: asyncpg.Connection) -> None:
    await _seed_minimal(conn)
    await conn.execute("SET LOCAL ROLE deciguard_commit")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("DELETE FROM decisions")


async def test_i5_the_ledger_cannot_be_rewritten(conn: asyncpg.Connection) -> None:
    await _seed_minimal(conn)
    await conn.execute("SET LOCAL ROLE deciguard_commit")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("DELETE FROM ledger")


# ---------------------------------------------------------------- I2
async def test_i2_capture_role_cannot_read_decisions(conn: asyncpg.Connection) -> None:
    """Capture proposes and stops. It cannot even see the graph."""
    await _seed_minimal(conn)
    await conn.execute("SET LOCAL ROLE deciguard_capture")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.fetch("SELECT * FROM decisions")


async def test_i2_capture_role_cannot_write_decisions(conn: asyncpg.Connection) -> None:
    await _seed_minimal(conn)
    await conn.execute("SET LOCAL ROLE deciguard_capture")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute(
            "INSERT INTO decisions (decision_id,project_id,session_id,signed_by,"
            "signed_at,base_tier,statement,chosen_option,blast_radius_declared,"
            "ledger_seq) VALUES ('X','PR_T','S','P_T',now(),0,'x','x','local',1)"
        )


# ------------------------------------------------- the gate's own limits
async def test_gate_role_may_read_but_never_write_decisions(
    conn: asyncpg.Connection,
) -> None:
    await _seed_minimal(conn)
    await conn.execute("SET LOCAL ROLE deciguard_gate")

    assert (await conn.fetchval("SELECT count(*) FROM decisions WHERE decision_id = 'D_T'")) == 1

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("UPDATE decisions SET statement = 'tampered'")


async def test_gate_role_may_append_to_its_own_access_log(
    conn: asyncpg.Connection,
) -> None:
    """Governance you cannot audit is theatre, so the gate must be able to
    record what it did — and nothing more."""
    await conn.execute("SET LOCAL ROLE deciguard_gate")

    # Assert the delta, not an absolute count: a test that only passes on an
    # empty database is a test that will fail on someone else's laptop.
    before = await conn.fetchval("SELECT count(*) FROM access_log")
    await conn.execute("INSERT INTO access_log (consumer_type) VALUES ('human')")
    after = await conn.fetchval("SELECT count(*) FROM access_log")
    assert after == before + 1


# --------------------------------------------- base_tier consistency rule
async def test_base_tier_must_equal_the_lowest_field_tier(
    conn: asyncpg.Connection,
) -> None:
    """A decision's existence cannot be more secret than its most secret field.

    Enforced by a deferred constraint trigger rather than application code:
    this is the one consistency rule that silently breaks the row filter if
    violated, so no code path may be able to forget it.
    """
    await conn.execute("INSERT INTO principals VALUES ('P_B','sub-b','B',NULL,TRUE,now())")
    await conn.execute("INSERT INTO projects VALUES ('PR_B','B',TRUE,now())")
    seq = await conn.fetchval(
        "INSERT INTO ledger (record_id,payload,principal_id,prev_hash,this_hash)"
        " VALUES ('D_B','{}','P_B','g','h-b') RETURNING seq"
    )
    await conn.execute(
        "INSERT INTO decisions (decision_id,project_id,session_id,signed_by,signed_at,"
        "base_tier,statement,chosen_option,blast_radius_declared,ledger_seq)"
        " VALUES ('D_B','PR_B','S_B','P_B',now(),0,'wrong','x','local',$1)",
        seq,
    )

    with pytest.raises(asyncpg.RaiseError, match="base_tier"):
        # base_tier says 0 (visible to everyone); the only field is tier 3.
        await conn.execute("INSERT INTO field_sensitivity VALUES ('D_B','statement',3,3,'human')")
        await conn.execute("SET CONSTRAINTS ALL IMMEDIATE")


# ------------------------------------------------------- the happy path
async def test_a_signed_decision_round_trips(conn: asyncpg.Connection) -> None:
    """Step 2's 'done when': insert one row and read it back."""
    await _seed_minimal(conn)

    row = await conn.fetchrow(
        "SELECT decision_id, project_id, base_tier,"
        " blast_radius_declared::text AS radius, is_current"
        " FROM decisions WHERE decision_id = 'D_T'"
    )
    assert row is not None
    assert row["project_id"] == "PR_T"
    assert row["base_tier"] == 2
    assert row["radius"] == "module"
    assert row["is_current"] is True
