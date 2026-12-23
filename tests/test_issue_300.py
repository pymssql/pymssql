"""Characters outside the BMP can be sent and read back.

Issue: https://github.com/pymssql/pymssql/issues/300
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

TEXTS = pytest.mark.parametrize("text", [
    "\U0001f33a",
    "a\U0001f33ab",
    "\U0001f33a\U0001f33a",
], ids=["alone", "inside", "pair"])


@pytest.fixture
def conn():
    with pymssqlconn(charset="UTF-8") as connection:
        yield connection


@TEXTS
def test_supplementary_character_round_trip(conn, text):
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE #t (name nvarchar(max))")
    cursor.execute("INSERT INTO #t VALUES (%s)", (text,))
    cursor.execute("SELECT name, DATALENGTH(name) FROM #t")

    # Each character outside the BMP is stored as a surrogate pair.
    assert cursor.fetchone() == (text, len(text.encode("utf-16-le")))


@TEXTS
def test_supplementary_character_execute_non_query(conn, text):
    # The call from the issue: the parameter ends right before the closing quote.
    conn._conn.execute_non_query("CREATE TABLE #t (name nvarchar(max))")
    conn._conn.execute_non_query("INSERT INTO #t (name) VALUES (%s);", text)

    assert conn._conn.execute_scalar("SELECT name FROM #t") == text
