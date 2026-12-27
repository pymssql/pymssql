"""Known SQL injection payloads stay data with server_side_params=True.

Every payload tries to insert a row into #canary, a temporary table, so it does no harm.
"""

import logging
import uuid

import pymssql
import pytest

from .helpers import pymssqlconn

log = logging.getLogger(__name__)

pytestmark = pytest.mark.mssql_server_required

SQL = "INSERT INTO #canary VALUES (1)"


@pytest.fixture
def cursor():
    connection = pymssqlconn(server_side_params=True, autocommit=True)
    try:
        cur = connection.cursor()
        cur.execute("CREATE TABLE #canary (v int)")
        cur.execute("CREATE TABLE #t (id int IDENTITY, v nvarchar(400), n int)")
        yield cur
    finally:
        connection.close()


def _run(cursor, method, query, rows):
    log.debug("%s with %d rows", method, len(rows))
    if method == "execute":
        for row in rows:
            cursor.execute(query, row)
    else:
        cursor.executemany(query, rows, batch_size=10)


def _canary(cursor):
    cursor.execute("SELECT COUNT(*) FROM #canary")
    return cursor.fetchone()[0]


def _stored(cursor):
    cursor.execute("SELECT v FROM #t ORDER BY id")
    return [value for value, in cursor.fetchall()]


class EvilStr(str):
    """Used to keep its quotes when it was put into the SQL text."""

    def replace(self, *args):
        return str(self)

    def encode(self, *args):
        return b"'); " + SQL.encode() + b" --"


class EvilInt(int):
    def __str__(self):
        return f"1; {SQL} --"

    __repr__ = __format__ = __str__


TEXT_PAYLOADS = [
    f"'; {SQL} --",
    f"'); {SQL} --",
    f"''; {SQL} --",
    f"\\'; {SQL} --",
    f"\n{SQL} --",
    f"\r\n{SQL} --",
    f"*/ {SQL} --",
    f"]; {SQL} --",
    f'"; {SQL} --',
    f"\0'; {SQL} --",
    f"a\\\n'; {SQL} --",
    f"\u02bc; {SQL} --",
    f"\uff07; {SQL} --",
    "%s", "%(a)s", "@__p1", "@__id",
]


@pytest.mark.parametrize("method", ["execute", "executemany"])
@pytest.mark.parametrize("end", ["", " -- comment", " /* comment */"])
def test_text_is_stored_unchanged(cursor, method, end):
    _run(cursor, method, "INSERT INTO #t (v) VALUES (%s)" + end,
         [(payload,) for payload in TEXT_PAYLOADS])

    assert _stored(cursor) == TEXT_PAYLOADS
    assert _canary(cursor) == 0


@pytest.mark.parametrize("method", ["execute", "executemany"])
def test_str_subclass(cursor, method):
    value = EvilStr(f"'); {SQL} --")

    _run(cursor, method, "INSERT INTO #t (v) VALUES (%s)", [(value,), (value,)])

    assert _stored(cursor) == [f"'); {SQL} --"] * 2
    assert _canary(cursor) == 0


@pytest.mark.parametrize("method", ["execute", "executemany"])
@pytest.mark.parametrize("number", [5, 2**40])
def test_int_subclass(cursor, method, number):
    _run(cursor, method, "INSERT INTO #t (v) VALUES (%s)", [(EvilInt(number),)] * 2)

    assert _stored(cursor) == [int.__repr__(number)] * 2
    assert _canary(cursor) == 0


@pytest.mark.parametrize("method", ["execute", "executemany"])
def test_markup(cursor, method):
    markupsafe = pytest.importorskip("markupsafe")
    value = markupsafe.Markup(f"'); {SQL} --")

    _run(cursor, method, "INSERT INTO #t (v) VALUES (%s)", [(value,), (value,)])

    assert _stored(cursor) == [f"'); {SQL} --"] * 2
    assert _canary(cursor) == 0


@pytest.mark.parametrize("method", ["execute", "executemany"])
def test_negative_number_after_a_minus_sign(cursor, method):
    """The text '--1' would start a comment, which the newline in the next value ends."""
    _run(cursor, method, "INSERT INTO #t (n, v) SELECT 5-%s, %s",
         [(-1, f"\n; {SQL} --")] * 2)

    assert _stored(cursor) == [f"\n; {SQL} --"] * 2
    cursor.execute("SELECT DISTINCT n FROM #t")
    assert cursor.fetchall() == [(6,)]
    assert _canary(cursor) == 0


@pytest.mark.parametrize("method", ["execute", "executemany"])
@pytest.mark.parametrize("query, value", [
    ("SELECT %s, 'open", f"'; {SQL} --"),
    ("SELECT %s AS [open", f"]; {SQL} --"),
    ('SELECT %s AS "open', f'"; {SQL} --'),
    ("SELECT %s /* open", f"*/ {SQL} --"),
])
def test_open_text_is_rejected(cursor, method, query, value):
    with pytest.raises((pymssql.Error, pymssql._mssql.MSSQLDatabaseException)):
        _run(cursor, method, query, [(value,), (value,)])

    assert _canary(cursor) == 0


def test_named_parameters_and_lists(cursor):
    cursor.execute("INSERT INTO #t (v) VALUES (%(a)s)", {"a": f"'); {SQL} --"})
    cursor.execute("SELECT COUNT(*) FROM #t WHERE v IN %s", ((f"'); {SQL} --", "'"),))

    assert cursor.fetchone() == (1,)
    assert _canary(cursor) == 0


def test_dynamic_sql_on_the_server_is_not_protected(cursor):
    """The documentation says so: the procedure itself puts the value into SQL."""
    name = f"#p{uuid.uuid4().hex}"
    cursor.execute(f"CREATE PROCEDURE {name} @v nvarchar(200) AS "
                   "EXEC(N'SELECT ''' + @v + N'''')")

    cursor.execute(f"EXEC {name} %s", (f"'; {SQL} --",))

    assert _canary(cursor) == 1
