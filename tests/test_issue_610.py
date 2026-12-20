"""A lone surrogate in an nvarchar value does not lose the row.

UTF-8 cannot represent a lone surrogate, so FreeTDS replaces it with "?".

Issue: https://github.com/pymssql/pymssql/issues/610
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def cursor():
    connection = pymssqlconn(autocommit=True)
    yield connection.cursor()
    connection.close()


def test_surrogate_is_replaced(cursor):
    cursor.execute("SELECT N'a' + NCHAR(0xDC88) + N'b'")

    assert cursor.fetchall() == [("a?b",)]


def test_other_rows_are_returned(cursor):
    cursor.execute("SELECT N'first' UNION ALL SELECT NCHAR(0xDC88)"
                   " UNION ALL SELECT N'last'")

    assert cursor.fetchall() == [("first",), ("?",), ("last",)]


def test_surrogate_in_long_value(cursor):
    cursor.execute("SELECT REPLICATE(CAST(N'a' AS nvarchar(max)), 5000) + NCHAR(0xDC88)")

    assert cursor.fetchall() == [("a" * 5000 + "?",)]


@pytest.mark.xfail(reason="FreeTDS drops a high surrogate at the end of a value"
                          " (FreeTDS/freetds#767)")
def test_high_surrogate_at_end(cursor):
    cursor.execute("SELECT N'a' + NCHAR(0xD83D)")

    assert cursor.fetchall() == [("a?",)]


@pytest.mark.xfail(reason="FreeTDS closes the connection (FreeTDS/freetds#767)")
def test_high_surrogate_at_end_of_nvarchar_max(cursor):
    cursor.execute("SELECT CAST(N'a' + NCHAR(0xD83D) AS nvarchar(max))")

    assert cursor.fetchall() == [("a?",)]
