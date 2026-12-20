"""DATETIME2 values keep their microseconds with use_datetime2=True.

Issue: https://github.com/pymssql/pymssql/issues/608
"""

import datetime

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    connection = pymssqlconn(autocommit=True)
    yield connection
    connection.close()


VALUE = datetime.datetime(2018, 6, 1, 13, 38, 3, 499001)


@pytest.fixture
def datetime2_conn():
    connection = pymssqlconn(autocommit=True, use_datetime2=True)
    yield connection
    connection.close()


def test_datetime2_round_trip(datetime2_conn):
    cursor = datetime2_conn.cursor()
    cursor.execute("CREATE TABLE #t (d datetime2(6), t time(6))")
    cursor.execute("INSERT INTO #t VALUES (%s, %s)", (VALUE, VALUE.time()))
    cursor.execute("SELECT d, t FROM #t")

    assert cursor.fetchone() == (VALUE, VALUE.time())


def test_datetime2_in_where_clause(datetime2_conn):
    """A value read from the table finds its row again (#892)."""
    cursor = datetime2_conn.cursor()
    cursor.execute("CREATE TABLE #t (d datetime2(6), done bit)")
    cursor.execute("INSERT INTO #t VALUES ('2018-06-01 13:38:03.499001', 0)")
    cursor.execute("SELECT d FROM #t")
    value = cursor.fetchone()[0]
    cursor.execute("UPDATE #t SET done = 1 WHERE d = %s", (value,))

    assert cursor.rowcount == 1


def test_milliseconds_are_kept_by_default(conn):
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE #t (d datetime2(6))")
    cursor.execute("INSERT INTO #t VALUES (%s)", (VALUE,))
    cursor.execute("SELECT d FROM #t")

    assert cursor.fetchone()[0] == VALUE.replace(microsecond=499000)


def test_datetime2_class_keeps_microseconds_by_default(conn):
    """pymssql.datetime2 keeps microseconds without use_datetime2=True."""
    value = pymssql.datetime2(2018, 6, 1, 13, 38, 3, 499001)
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE #t (d datetime2(6))")
    cursor.execute("INSERT INTO #t VALUES (%s)", (value,))
    cursor.execute("SELECT d FROM #t WHERE d = %s", (value,))

    assert cursor.fetchone() == (VALUE,)
