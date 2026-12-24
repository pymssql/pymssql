"""_mssql.MSSQLConnection.execute_many() is an alias of executemany().

Issue: https://github.com/pymssql/pymssql/issues/904
"""

import pytest

pytestmark = pytest.mark.mssql_server_required


def test_execute_many(mssql_conn):
    mssql_conn.execute_non_query("CREATE TABLE #t (a int)")
    mssql_conn.execute_many("INSERT INTO #t VALUES (%d)", [(1,), (2,), (3,)], 2)

    assert mssql_conn.execute_scalar("SELECT SUM(a) FROM #t") == 6
