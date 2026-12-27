"""A connection killed by the server raises DB-API errors and does not crash.

Issues:

- https://github.com/pymssql/pymssql/issues/406,
  https://github.com/pymssql/pymssql/issues/500,
  https://github.com/pymssql/pymssql/issues/538,
  https://github.com/pymssql/pymssql/issues/697 -- the process crashed when the
  server closed a connection, e.g. in a failover
- https://github.com/pymssql/pymssql/issues/453 -- later calls raised TypeError
  from get_header()

A session killed with KILL stands in for a failover, which is not tested.
"""

import time
import uuid

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    # KILL cannot run in a transaction, and it takes no variable as the session id.
    with pymssqlconn(autocommit=True, server_side_params=False) as connection:
        cursor = connection.cursor()
        # Without VIEW SERVER STATE, sys.dm_exec_sessions shows only the login's own
        # session, and killed_conn could not wait for the killed one to go.
        cursor.execute("SELECT HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY CONNECTION'),"
                       " HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE')")
        if not all(cursor.fetchone()):
            pytest.skip("The test login may not kill sessions or see them")
        yield connection


@pytest.fixture
def killed_conn(conn):
    """A connection whose session was killed while it had an open cursor."""
    # The server reuses the IDs of ended sessions, so wait for the name to go.
    program = f"pymssql_test_{uuid.uuid4().hex[:8]}"
    victim = pymssqlconn(appname=program)
    try:
        cursor = victim.cursor()
        cursor.execute("SELECT @@SPID")
        spid = cursor.fetchone()[0]
        conn.cursor().execute("KILL %d", (spid,))
        deadline = time.monotonic() + 10
        check = conn.cursor()
        while True:
            check.execute("SELECT COUNT(*) FROM sys.dm_exec_sessions WHERE program_name = %s",
                          (program,))
            if check.fetchone()[0] == 0:
                break
            if time.monotonic() > deadline:
                pytest.fail(f"session {spid} was not killed")
            time.sleep(0.05)
        yield victim
    finally:
        victim.close()


def test_execute_on_killed_connection(killed_conn):
    cursor = killed_conn.cursor()
    with pytest.raises(pymssql.OperationalError):
        cursor.execute("SELECT 1 AS a")

    # Later calls must fail cleanly too, not with a TypeError (#453), a hang or
    # memory corruption (#500, #538, #697).
    for _ in range(3):
        with pytest.raises(pymssql.InterfaceError, match="Not connected"):
            cursor.execute("SELECT 1 AS a")
    # pymssql has no public way to tell that a connection is closed.
    assert not killed_conn._conn.connected


def test_killed_connections_do_not_affect_others(conn, killed_conn):
    with pytest.raises(pymssql.OperationalError):
        killed_conn.cursor().execute("SELECT 1")
    killed_conn.close()

    cursor = conn.cursor()
    cursor.execute("SELECT 1")
    assert cursor.fetchall() == [(1,)]
