"""Cursor.rowcount describes the last callproc(), not the query before it."""

from decimal import Decimal

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def cursor():
    with pymssqlconn(autocommit=True) as connection:
        cursor = connection.cursor()
        cursor.execute("CREATE TABLE #t (i int); INSERT #t VALUES (1), (2), (3), (4), (5)")
        yield cursor


def run_previous_query(cursor):
    cursor.execute("SELECT i FROM #t")
    cursor.fetchall()
    assert cursor.rowcount == 5


def test_procedure_that_changes_rows(cursor):
    cursor.execute("CREATE PROCEDURE #p AS UPDATE #t SET i = 0 WHERE i < 4")
    run_previous_query(cursor)

    cursor.callproc("#p")

    assert cursor.rowcount == 3


def test_procedure_that_returns_rows(cursor):
    cursor.execute("CREATE PROCEDURE #p AS SELECT i FROM #t WHERE i < 3")
    run_previous_query(cursor)

    cursor.callproc("#p")
    assert cursor.rowcount == -1  # not known until all rows have been fetched

    assert cursor.fetchall() == [(1,), (2,)]
    assert cursor.rowcount == 2


def test_failed_call(cursor):
    cursor.execute("CREATE PROCEDURE #p AS RAISERROR('failed', 16, 1)")
    run_previous_query(cursor)

    with pytest.raises(pymssql.DatabaseError, match="failed"):
        cursor.callproc("#p")

    assert cursor.rowcount == 0


def test_procedure_that_does_not_count_rows(cursor):
    cursor.execute("CREATE PROCEDURE #p AS SET NOCOUNT ON; UPDATE #t SET i = 0")
    run_previous_query(cursor)

    cursor.callproc("#p")

    assert cursor.rowcount == -1


def test_procedure_that_changes_and_returns_rows(cursor):
    cursor.execute("CREATE PROCEDURE #p AS "
                   "UPDATE #t SET i = i WHERE i < 4; SELECT i FROM #t WHERE i < 3")
    run_previous_query(cursor)

    cursor.callproc("#p")
    assert cursor.rowcount == -1

    assert cursor.fetchall() == [(1,), (2,)]
    assert cursor.rowcount == 2


def test_iteration_counts_like_after_execute(cursor):
    cursor.execute("CREATE PROCEDURE #p AS SELECT i FROM #t WHERE i < 3")

    def row_numbers():
        return [cursor.rownumber] + [cursor.rownumber for _ in cursor]

    cursor.execute("EXEC #p")
    expected = row_numbers()
    run_previous_query(cursor)
    cursor.callproc("#p")

    assert row_numbers() == expected


def test_bad_decimal_output_value(cursor):
    cursor.execute("CREATE PROCEDURE #p @out varchar(9) OUTPUT AS SET @out = 'abc'")
    run_previous_query(cursor)

    with pytest.raises(pymssql.InterfaceError, match="is not a number"):
        cursor.callproc("#p", (pymssql.output(Decimal),))

    assert cursor.rowcount == 0
