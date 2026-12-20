"""Leaving the context manager or calling close() ends the server session.

Issue: https://github.com/pymssql/pymssql/issues/596
"""

import time
import uuid

import pytest

import pymssql

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def monitor():
    """A connection that watches the sessions of the connection under test."""
    connection = pymssqlconn(autocommit=True)
    try:
        cursor = connection.cursor()
        # Without this permission sys.dm_exec_sessions shows only the own session.
        cursor.execute("SELECT HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE')")
        if not cursor.fetchone()[0]:
            pytest.skip("needs VIEW SERVER STATE to see other sessions")
        yield connection
    finally:
        connection.close()


def _sessions(monitor, program):
    cursor = monitor.cursor()
    cursor.execute("SELECT COUNT(*) FROM sys.dm_exec_sessions WHERE program_name = %s",
                   (program,))
    return cursor.fetchone()[0]


def _wait_for_no_sessions(monitor, program):
    deadline = time.monotonic() + 10
    while _sessions(monitor, program) and time.monotonic() < deadline:
        time.sleep(0.05)
    return _sessions(monitor, program)


class _Error(Exception):
    pass


@pytest.mark.parametrize("ending", ["with", "with-exception", "close"])
def test_session_ends(monitor, ending):
    program = f"pymssql_test_{uuid.uuid4().hex[:8]}"
    # Open a new connection rather than using a fixture: its lifetime is what is
    # tested.
    connection = pymssqlconn(appname=program)
    try:
        assert _sessions(monitor, program) == 1
        if ending == "with":
            with connection, connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        elif ending == "with-exception":
            with pytest.raises(_Error):
                with connection, connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                    raise _Error
        else:
            connection.close()

        assert _wait_for_no_sessions(monitor, program) == 0
    finally:
        connection.close()  # closing a closed connection does nothing


def test_session_ends_while_cursor_alive(monitor):
    # The script in the issue left a cursor outside any with block. A cursor that
    # still has unread rows and is still referenced must not keep the session open.
    program = f"pymssql_test_{uuid.uuid4().hex[:8]}"
    connection = pymssqlconn(appname=program)
    try:
        assert _sessions(monitor, program) == 1
        cursor = connection.cursor()
        cursor.execute("SELECT 1 UNION ALL SELECT 2")
        connection.close()

        assert _wait_for_no_sessions(monitor, program) == 0
        # Use the cursor after the check so that it is alive during it.
        with pytest.raises(pymssql.InterfaceError):
            cursor.fetchall()
    finally:
        connection.close()
