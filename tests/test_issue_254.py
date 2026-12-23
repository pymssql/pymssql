"""Fetching without a result set raises a clear OperationalError.

Issue: https://github.com/pymssql/pymssql/issues/254
"""

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    with pymssqlconn() as connection:
        yield connection


@pytest.mark.parametrize("fetch", ["fetchone", "fetchmany", "fetchall"])
def test_fetch_after_statement_without_result_set(conn, fetch):
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE #t (a int)")
    cursor.execute("UPDATE #t SET a = 1")

    with pytest.raises(pymssql.OperationalError, match="has no resultset"):
        getattr(cursor, fetch)()


def test_fetch_empty_result_set(conn):
    cursor = conn.cursor()
    cursor.execute("SELECT 1 AS a WHERE 1 = 0")

    assert cursor.fetchall() == []
    assert cursor.fetchone() is None
