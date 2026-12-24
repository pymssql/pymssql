"""Output parameters of a procedure that returns rows are available.

Issue: https://github.com/pymssql/pymssql/issues/714
"""

import pymssql
import pytest
from pymssql import _mssql

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    connection = pymssqlconn(autocommit=True)
    yield connection
    connection.close()


@pytest.fixture
def cursor(conn):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #rows @in int, @out int OUTPUT AS BEGIN "
                   "SET NOCOUNT ON; SET @out = @in * 2; "
                   "SELECT 1 AS a UNION ALL SELECT 2; SELECT 3 AS b; RETURN 7 END")
    cursor.execute("CREATE PROCEDURE #norows @in int, @out int OUTPUT AS BEGIN "
                   "SET NOCOUNT ON; SET @out = @in * 2; RETURN 7 END")
    return cursor


def test_output_parameters_after_all_result_sets(cursor):
    result = cursor.callproc("#rows", (5, pymssql.output(int)))

    # The server sends output values after the rows, so they are not known yet.
    assert result == (5, None)
    assert cursor.returnvalue is None
    assert cursor.proc_params == (5, None)

    assert cursor.fetchall() == [(1,), (2,)]
    assert cursor.nextset()
    assert cursor.fetchall() == [(3,)]
    assert cursor.nextset() is None

    assert cursor.proc_params == (5, 10)
    assert cursor.returnvalue == 7


def test_output_parameters_when_rows_are_skipped(cursor):
    cursor.callproc("#rows", (5, pymssql.output(int)))
    while cursor.nextset():
        pass

    assert cursor.proc_params == (5, 10)
    assert cursor.returnvalue == 7


def test_output_parameters_without_rows(cursor):
    result = cursor.callproc("#norows", (5, pymssql.output(int)))

    assert result == (5, 10)
    assert cursor.proc_params == (5, 10)
    assert cursor.returnvalue == 7


def test_next_execute_forgets_the_procedure(cursor):
    cursor.callproc("#norows", (5, pymssql.output(int)))
    cursor.execute("SELECT 1")

    assert cursor.returnvalue is None
    assert cursor.proc_params is None
    assert cursor.fetchall() == [(1,)]
    assert cursor.nextset() is None
    assert cursor.proc_params is None


def test_other_cursor_does_not_change_the_result(conn, cursor):
    """Cursors of one connection share its results, so a call may be interrupted."""
    cursor.callproc("#rows", (5, pymssql.output(int)))
    other = conn.cursor()
    other.callproc("#norows", (50, pymssql.output(int)))

    assert cursor.nextset() is None
    assert cursor.proc_params == (5, None)
    assert cursor.returnvalue is None
    assert other.proc_params == (50, 100)


def test_known_return_status_is_kept(conn, cursor):
    cursor.callproc("#norows", (5, pymssql.output(int)))
    conn.cursor().execute("SELECT 1")

    assert cursor.nextset() is None
    assert cursor.returnvalue == 7
    assert cursor.proc_params == (5, 10)


def test_read_outputs_on_closed_connection(conn, cursor):
    proc = conn._conn.init_procedure("#norows")
    proc.bind(1, _mssql.SQLINT4, "@in")
    proc.bind(None, _mssql.SQLINT4, "@out", output=True)
    proc.execute()
    conn.close()

    with pytest.raises(_mssql.MSSQLDriverException, match="Not connected"):
        proc.read_outputs()
