"""executemany() keeps the end of one query away from the next one."""

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def cursor():
    connection = pymssqlconn(autocommit=True)
    try:
        cur = connection.cursor()
        cur.execute("CREATE TABLE #t (id int IDENTITY, v nvarchar(100), size int)")
        yield cur
    finally:
        connection.close()


def _values(cursor):
    cursor.execute("SELECT v FROM #t ORDER BY id")
    return [row[0] for row in cursor.fetchall()]


@pytest.mark.parametrize("batch_size", [1, 2, 3, 10])
@pytest.mark.parametrize("end", [
    "", ";", " -- audit", "; -- audit", " -- audit\n", " -- audit\r\n", " /* audit */",
])
def test_every_row_is_inserted(cursor, end, batch_size):
    cursor.executemany("INSERT INTO #t (v) VALUES (%s)" + end,
                       [("a",), ("b",), ("c",)], batch_size=batch_size)

    assert _values(cursor) == ["a", "b", "c"]


@pytest.mark.parametrize("batch_size", [1, 2, 3, 10])
@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n"])
def test_value_is_not_executed(cursor, newline, batch_size):
    """The newline in the value used to end the comment of the previous query."""
    values = ["a", f"b{newline}INSERT INTO #t (v) VALUES (1) --", "c"]

    cursor.executemany("INSERT INTO #t (v) VALUES (%s) -- audit",
                       [(value,) for value in values], batch_size=batch_size)

    assert _values(cursor) == values


@pytest.mark.parametrize("batch_size", [1, 2, 10])
@pytest.mark.parametrize("query, value", [
    ("SELECT %s AS v, 'open", "; {sql}"),
    ("SELECT %s AS v, 'it''s '' open''", "; {sql}"),
    ('SELECT %s AS "open', 'x"; {sql}'),
    ("SELECT %s AS [open", "x]; {sql}"),
    ("SELECT %s AS [open]]", "x]; {sql}"),
    ("SELECT %s AS v /* open", "*/ {sql}"),
    ("SELECT %s AS v /* a /* b */ open", "*/ {sql}"),
])
def test_unterminated_query_is_rejected(cursor, query, value, batch_size):
    """The next query used to end the open text, and its value was executed."""
    value = value.format(sql="INSERT INTO #t (v) VALUES (1) --")

    with pytest.raises((pymssql.Error, pymssql._mssql.MSSQLDatabaseException)):
        cursor.executemany(query, [("a",), (value,)], batch_size=batch_size)

    assert _values(cursor) == []


def test_batches_are_split_by_size(cursor):
    """A batch with its separators is not longer than max_query_size."""
    limit = 5000
    cursor.connection._conn.max_query_size = limit
    # Not a multiple of the batch size: with server-side parameters all full batches have
    # the same length, and only the last one differs.
    rows = [(str(i),) for i in range(101)]

    cursor.executemany(
        "INSERT INTO #t (v, size) SELECT %s, DATALENGTH(s.text) / 2 "
        "FROM sys.dm_exec_requests r CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) s "
        "WHERE r.session_id = @@SPID", rows, batch_size=1000)

    assert _values(cursor) == [row[0] for row in rows]
    cursor.execute("SELECT COUNT(DISTINCT size), MAX(size) FROM #t")
    sizes, largest = cursor.fetchone()
    assert sizes > 1
    assert largest <= limit
