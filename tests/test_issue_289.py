"""Server error messages are str, decoded with the connection charset.

Issue: https://github.com/pymssql/pymssql/issues/289
"""

import pymssql
import pytest

from pymssql import _mssql

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

THROW = "THROW 50001, N'Привет', 1"


@pytest.fixture
def conn():
    with pymssqlconn(charset="UTF-8") as connection:
        yield connection


def test_operational_error_text_is_str(conn):
    with pytest.raises(pymssql.OperationalError) as excinfo:
        conn.cursor().execute(THROW)

    number, text = excinfo.value.args
    assert number == 50001
    assert isinstance(text, str)
    assert text.startswith("Привет")
    assert "Привет" in str(excinfo.value)


def test_mssql_exception_attributes_are_str(conn):
    with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
        conn._conn.execute_non_query(THROW)

    exc = excinfo.value
    assert exc.args[0] == (50001, exc.text)
    assert exc.text.startswith("Привет")
    assert isinstance(exc.srvname, str) and exc.srvname
    assert exc.procname == ""
    assert exc.message.endswith("\n" + exc.text)


def test_procname_is_str(conn):
    conn._conn.execute_non_query(
        "CREATE PROCEDURE #fail_289 AS RAISERROR(N'Ошибка', 16, 1)")
    with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
        conn._conn.execute_non_query("EXEC #fail_289")

    exc = excinfo.value
    procname = exc.procname
    assert exc.text.startswith("Ошибка")
    assert procname.startswith("#fail_289")
    assert f"procedure {procname}, line" in exc.message

    # A later error must not change the attributes of this one.
    with pytest.raises(_mssql.MSSQLDatabaseException):
        conn._conn.execute_non_query(THROW)
    assert exc.procname == procname
