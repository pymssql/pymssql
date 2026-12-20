"""An empty string passed to a stored procedure is not NULL.

Issue: https://github.com/pymssql/pymssql/issues/243
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

PROCEDURE = "CREATE PROCEDURE #p @v varchar(20) AS SELECT DATALENGTH(@v)"


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="FreeTDS dbrpcparam() sends an empty value as NULL")
def test_callproc_empty_string():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute(PROCEDURE)
        cursor.callproc("#p", ("",))

        assert cursor.fetchone()[0] == 0


def test_execute_empty_string():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute(PROCEDURE)
        cursor.execute("EXEC #p %s", ("",))

        assert cursor.fetchone()[0] == 0
