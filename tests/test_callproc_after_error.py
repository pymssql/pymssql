"""A callproc() that fails does not break the next one."""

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


@pytest.mark.parametrize("failing", ["#p", "#other"])
def test_callproc_after_unsupported_argument(conn, failing):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @a int, @b int = 0 AS SELECT @a, @b")
    with pytest.raises(pymssql.InterfaceError, match="database type"):
        cursor.callproc(failing, (1, object()))

    cursor.callproc("#p", (2,))
    assert cursor.fetchall() == [(2, 0)]


def test_only_the_last_prepared_call_can_run(conn):
    first = conn._conn.init_procedure("sp_who")
    second = conn._conn.init_procedure("sp_who")

    with pytest.raises(_mssql.MSSQLDriverException, match="Another"):
        first.bind("sa", _mssql.SQLVARCHAR)
    with pytest.raises(_mssql.MSSQLDriverException, match="Another"):
        first.execute()
    second.execute()
