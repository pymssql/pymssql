"""Queries with parameters sent through sp_executesql (server_side_params=True)."""

import datetime
import logging
import os
import uuid
from decimal import Decimal

import pymssql
import pytest
from pymssql import _mssql

from .helpers import config, mssqlconn, pymssqlconn

log = logging.getLogger(__name__)

pytestmark = pytest.mark.mssql_server_required


def _connection(server_side_params, **kwargs):
    # "Off" is passed explicitly as well: the helpers can turn the option on.
    kwargs.setdefault("autocommit", True)
    log.debug("connect with server_side_params=%s", server_side_params)
    return pymssqlconn(server_side_params=server_side_params, **kwargs)


@pytest.fixture
def conn():
    connection = _connection(True)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def cursor(conn):
    return conn.cursor()


@pytest.fixture
def text_cursor():
    """A cursor that quotes the parameters on the client."""
    connection = _connection(False)
    try:
        yield connection.cursor()
    finally:
        connection.close()


@pytest.fixture
def low(conn):
    """The _mssql connection."""
    return conn._conn


def scalar(cursor, query, *params):
    cursor.execute(query, *params)
    return cursor.fetchone()[0]


def uses_rpc(cursor):
    """Return True if a query with a parameter runs inside sp_executesql."""
    return scalar(cursor, "SELECT @@NESTLEVEL WHERE 1 = %s", (1,)) > 0


# --- Values -------------------------------------------------------------------------

ZONE = datetime.timezone(datetime.timedelta(hours=2))

# A value and the type of a column that holds it.
VALUES = [
    (True, "bit"),
    (5, "int"),
    (-2**31, "int"),
    (2**40, "bigint"),
    (10**38 - 1, "decimal(38,0)"),
    (1.5, "float"),
    (Decimal("1.50"), "decimal(10,2)"),
    (Decimal("-0.12345678901234567890123456789012345678"), "decimal(38,38)"),
    (Decimal("1E+50"), "float"),
    ("text", "nvarchar(50)"),
    ("it's \u4e2d \U0001f600", "nvarchar(50)"),
    ("\u4e2d" * 5000, "nvarchar(max)"),
    ("x" * 100000, "nvarchar(max)"),
    (uuid.UUID(int=5), "uniqueidentifier"),
    (b"ascii", "varchar(50)"),
    (b"a" * 9000, "varchar(max)"),
    (b"\xff\0\x01", "varbinary(50)"),
    (b"\xff" * 9000, "varbinary(max)"),
    (bytearray(b"abc"), "varbinary(50)"),
    (datetime.datetime(2026, 1, 2, 3, 4, 5, 677000), "datetime"),
    (datetime.datetime(2026, 1, 2, 3, 4, 5, 678000), "datetime2"),
    (datetime.datetime(2026, 1, 2, 3, 4, 5, 0, ZONE), "datetimeoffset"),
    (_mssql.datetime2(2026, 1, 2, 3, 4, 5, 678901), "datetime2"),
    (datetime.date(2026, 1, 2), "date"),
    (datetime.time(3, 4, 5, 6), "time"),
    (None, "int"),
    (None, "varbinary(10)"),
    ("", "nvarchar(10)"),
    (b"", "varchar(10)"),
    (bytearray(), "varbinary(10)"),
]


@pytest.mark.parametrize("value, column_type", VALUES, ids=[
    f"{type(value).__name__}-{column_type}-{n}" for n, (value, column_type) in enumerate(VALUES)])
def test_value_is_stored_as_by_a_literal(cursor, text_cursor, value, column_type):
    stored = []
    for cur in (cursor, text_cursor):
        cur.execute(f"CREATE TABLE #v (v {column_type})")
        cur.execute("INSERT INTO #v VALUES (%s)", (value,))
        found = scalar(cur, "SELECT COUNT(*) FROM #v WHERE v = %s", (value,))
        stored.append((scalar(cur, "SELECT v FROM #v"), found))

    assert stored[0] == stored[1]
    assert stored[0][1] == (0 if value is None else 1)


def test_backslash_before_a_newline_is_kept(cursor):
    """SQL Server removes both from a literal."""
    assert scalar(cursor, "SELECT %s", ("a\\\nb",)) == "a\\\nb"


@pytest.mark.parametrize("value", ["a\0b", "\0", "a\0'; SELECT 1 --"])
def test_nul_is_kept(cursor, value):
    """In the SQL text it cuts the query off."""
    assert scalar(cursor, "SELECT %s", (value,)) == value


def test_only_a_float_has_another_type(cursor, text_cursor):
    assert isinstance(scalar(text_cursor, "SELECT %s", (1.5,)), Decimal)
    assert isinstance(scalar(cursor, "SELECT %s", (1.5,)), float)


@pytest.mark.parametrize("value, column_type, as_parameter, as_literal", [
    (1234567.89, "varchar(40)", "1.23457e+006", "1234567.89"),
    (1.005, "decimal(10,2)", Decimal("1.00"), Decimal("1.01")),
])
def test_float_is_converted_differently(
        cursor, text_cursor, value, column_type, as_parameter, as_literal):
    for cur, expected in ((cursor, as_parameter), (text_cursor, as_literal)):
        cur.execute(f"CREATE TABLE #v (v {column_type})")
        cur.execute("INSERT INTO #v VALUES (%s)", (value,))
        assert scalar(cur, "SELECT v FROM #v") == expected
        # A Decimal gives the same result in both modes.
        cur.execute("UPDATE #v SET v = %s", (Decimal(str(value)),))
        assert scalar(cur, "SELECT v FROM #v") == as_literal


def test_modulo_with_a_float(cursor, text_cursor):
    assert scalar(text_cursor, "SELECT 10 % %s", (3.5,)) == 3
    with pytest.raises(pymssql.Error) as excinfo:
        cursor.execute("SELECT 10 % %s", (3.5,))
    assert excinfo.value.number == 402
    assert scalar(cursor, "SELECT 10 % %s", (Decimal("3.5"),)) == 3


def test_whole_decimal_is_not_an_int(cursor, text_cursor):
    """The literal of Decimal('5') is 5, an int."""
    assert scalar(text_cursor, "SELECT %s / 2", (Decimal("5"),)) == 2
    assert scalar(cursor, "SELECT %s / 2", (Decimal("5"),)) == Decimal("2.5")


@pytest.mark.parametrize("value", [Decimal(0.1), Decimal(1.1)])
def test_decimal_with_too_many_digits(cursor, value):
    """The server would round the first and reject the second with error 8114."""
    cursor.execute("CREATE TABLE #v (v decimal(38,37))")
    with pytest.raises(ValueError, match="38"):
        cursor.execute("INSERT INTO #v VALUES (%s)", (value,))
    with pytest.raises(ValueError, match="38"):
        cursor.executemany("INSERT INTO #v VALUES (%s)", [(1,), (value,)], batch_size=10)
    assert scalar(cursor, "SELECT COUNT(*) FROM #v") == 0


@pytest.mark.parametrize("charset, value", [("cp1252", "\xe9\u20ac"), ("cp932", "\u30bd\u8868")])
def test_charset(charset, value):
    with _connection(True, charset=charset) as connection:
        cur = connection.cursor()
        assert uses_rpc(cur)
        assert scalar(cur, "SELECT %s + N'" + value + "'", (value,)) == value * 2


# --- Batch or procedure call ----------------------------------------------------------

def test_mode_of_a_query_with_parameters(cursor, text_cursor):
    assert uses_rpc(cursor)
    assert not uses_rpc(text_cursor)


@pytest.mark.parametrize("value", [None, "", b""])
def test_mode_does_not_depend_on_the_value(cursor, value):
    assert scalar(cursor, "SELECT @@NESTLEVEL, %s", (value,)) > 0


@pytest.mark.parametrize("args", [(), ((),), (None,), ({},)])
def test_query_without_placeholders_is_a_batch(cursor, args):
    cursor.execute("CREATE TABLE #t (v int)", *args)
    assert scalar(cursor, "SELECT COUNT(*) FROM #t") == 0


@pytest.mark.parametrize("length", [4001, 100_000])
def test_long_statement(cursor, length):
    query = "SELECT %s /*".ljust(length - 2, "x") + "*/"
    assert scalar(cursor, query, (5,)) == 5


def test_named_and_repeated_parameters(cursor):
    cursor.execute("SELECT %(a)s, %(b)s, %(a)s", {"a": "x", "b": 2})
    assert cursor.fetchall() == [("x", 2, "x")]


def test_repeated_expression_with_a_named_parameter(cursor):
    query = "SELECT {0}, COUNT(*) FROM (VALUES (1), (1)) AS t(v) GROUP BY {0}"
    cursor.execute(query.format("v + %(n)s"), {"n": 1})
    assert cursor.fetchall() == [(2, 2)]
    # Each %s is another parameter.
    with pytest.raises(pymssql.Error) as excinfo:
        cursor.execute(query.format("v + %s"), (1, 1))
    assert excinfo.value.number == 8120


# --- Results --------------------------------------------------------------------------

def test_result_sets(cursor):
    cursor.execute("SELECT %s; SELECT %s, 3", (1, 2))
    assert cursor.fetchall() == [(1,)]
    assert cursor.nextset()
    assert cursor.fetchall() == [(2, 3)]
    assert cursor.nextset() is None


def test_rowcount(cursor):
    cursor.execute("CREATE TABLE #t (v int)")
    cursor.execute("INSERT INTO #t VALUES (%s), (%s), (%s)", (1, 2, 3))
    assert cursor.rowcount == 3
    cursor.execute("UPDATE #t SET v = v + %s WHERE v > %s", (1, 1))
    assert cursor.rowcount == 2
    cursor.execute("SELECT v FROM #t WHERE v > %s", (0,))
    assert len(cursor.fetchall()) == cursor.rowcount == 3


def test_list(cursor):
    query = "SELECT v FROM (VALUES (1), (2), (3)) AS t(v) WHERE v IN %s ORDER BY v"
    cursor.execute(query, ((1, None, 3),))
    assert cursor.fetchall() == [(1,), (3,)]
    with pytest.raises(pymssql.ProgrammingError):
        cursor.execute(query, ((),))


def test_as_dict(conn):
    cur = conn.cursor(as_dict=True)
    cur.execute("SELECT %s AS a", (1,))
    assert cur.fetchall() == [{"a": 1}]
    with pytest.raises(pymssql.ColumnsWithoutNamesError):
        cur.execute("SELECT %s", (1,))


def test_mssql_methods(low):
    low.execute_query("SELECT %s AS a", (1,))
    assert [row["a"] for row in low] == [1]
    assert low.execute_row("SELECT %s AS a", (2,))["a"] == 2
    assert low.execute_scalar("SELECT %s", (3,)) == 3
    low.execute_non_query("CREATE TABLE #t (v int)")
    low.execute_non_query("INSERT INTO #t VALUES (%s), (%s)", (1, 2))
    assert low.rows_affected == 2
    # Unread rows of later results do not get in the way.
    low.execute_non_query("UPDATE #t SET v = %s; SELECT * FROM sys.objects", (1,))
    assert low.execute_scalar("SELECT SUM(v) FROM #t") == 2


@pytest.mark.parametrize("second, as_parameters, as_text", [
    ("UPDATE #t SET v = 0 WHERE v = 2", 1, 2),
    ("SELECT v FROM #t", -1, 2),
])
def test_rows_affected_by_several_statements(low, text_cursor, second, as_parameters, as_text):
    """Inside a procedure DB-Library stops only at statements that return rows."""
    text = text_cursor.connection._conn
    for connection, expected in ((low, as_parameters), (text, as_text)):
        connection.execute_non_query("CREATE TABLE #t (v int)")
        connection.execute_non_query("INSERT INTO #t VALUES (1), (2)")
        connection.execute_non_query(f"UPDATE #t SET v = v + %s; {second}", (1,))
        assert connection.rows_affected == expected


def test_execute_non_query_reports_a_later_error(low):
    with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
        low.execute_non_query("DECLARE @v int = %s; SELECT 1; SELECT 1 / 0", (1,))
    assert excinfo.value.number == 8134
    assert low.execute_scalar("SELECT %s", (1,)) == 1


def test_callproc_after_a_query(cursor):
    cursor.execute("CREATE PROCEDURE #p @a int, @b int OUTPUT AS SET @b = @a * 2")
    cursor.execute("SELECT %s", (1,))
    assert cursor.callproc("#p", (4, pymssql.output(int))) == (4, 8)
    assert scalar(cursor, "SELECT %s", (2,)) == 2


def test_prepared_procedure_is_not_sent_by_mistake(low):
    procedure = low.init_procedure("sp_who")
    assert low.execute_scalar("SELECT %s", (1,)) == 1
    with pytest.raises(_mssql.MSSQLDriverException, match="has been prepared"):
        procedure.execute()


# --- Errors ---------------------------------------------------------------------------

@pytest.mark.parametrize("query, params, error, number", [
    ("SELECT name FROM sys.objects ORDER BY %s", (1,), pymssql.Error, 1008),
    ("SELECT TOP %s name FROM sys.objects", (1,), pymssql.ProgrammingError, 102),
    ("SELECT DISTINCT v + %s FROM #u ORDER BY v + %s", (1, 1), pymssql.Error, 145),
    ("DECLARE @x xml = '<a>5</a>'; SELECT @x.value(%s, 'int')", ("(/a)[1]",),
     pymssql.Error, 8172),
    ("CREATE PROCEDURE #p AS SELECT %s", (1,), pymssql.Error, 156),
    ("CREATE VIEW v AS SELECT %s AS a", (1,), pymssql.Error, 156),
    ("CREATE FUNCTION f() RETURNS int AS BEGIN RETURN %s END", (1,),
     pymssql.Error, 156),
    ("SELECT COUNT(*) OVER (ORDER BY v ROWS %s PRECEDING) FROM #u", (2,),
     pymssql.Error, 102),
    ("SELECT 1 OPTION (MAXDOP %s)", (1,), pymssql.Error, 102),
    ("SELECT CAST('a' AS varchar(%s))", (5,), pymssql.Error, 102),
    ("SELECT 1 / %s", (0,), pymssql.OperationalError, 8134),
    ("INSERT INTO #u VALUES (%s), (%s)", (1, 1), pymssql.IntegrityError, 2627),
])
def test_server_error(cursor, query, params, error, number):
    cursor.execute("CREATE TABLE #u (v int PRIMARY KEY)")
    with pytest.raises(error) as excinfo:
        cursor.execute(query, params)
        cursor.fetchall()
    assert excinfo.value.number == number
    assert scalar(cursor, "SELECT %s", (1,)) == 1


def test_offset_and_fetch_accept_a_parameter(cursor):
    cursor.execute("SELECT v FROM (VALUES (1), (2), (3)) AS t(v) "
                   "ORDER BY v OFFSET %s ROWS FETCH NEXT %s ROWS ONLY", (1, 1))
    assert cursor.fetchall() == [(2,)]


def test_select_into_creates_wide_columns(cursor, text_cursor):
    """The new column has the type of the parameter, not that of the value."""
    query = ("SELECT %s AS a, %s AS b, %s AS c, CAST(%s AS nvarchar(50)) AS d INTO #w; "
             "SELECT TYPE_NAME(user_type_id), max_length FROM tempdb.sys.columns "
             "WHERE object_id = OBJECT_ID('tempdb..#w') ORDER BY column_id")
    for cur, widths in ((cursor, (8000, 8000, 8000)), (text_cursor, (6, 3, 1))):
        cur.execute(query, ("abc", b"abc", b"\xff", "abc"))
        assert cur.fetchall() == [
            ("nvarchar", widths[0]), ("varchar", widths[1]), ("varbinary", widths[2]),
            ("nvarchar", 100)]


def test_line_of_an_error(cursor, text_cursor):
    for cur in (cursor, text_cursor):
        with pytest.raises(pymssql.Error) as excinfo:
            cur.execute("DECLARE @v int;\nSET @v = %s;\nSET @v = 1 / 0", (1,))
        assert excinfo.value.line == 3


def test_number_of_parameters(cursor):
    values = tuple(range(2098))
    assert scalar(cursor, "SELECT COUNT(*) FROM (VALUES (1), (2098)) AS t(v) WHERE v IN %s",
                  (values,)) == 1
    with pytest.raises(pymssql.InterfaceError, match="2099.*2098"):
        cursor.execute("SELECT 1 WHERE 1 IN %s", (values + (0,),))
    # The id of an INSERT is returned in one more parameter.
    cursor.execute("CREATE TABLE #t (v int)")
    query = "INSERT INTO #t SELECT 1 WHERE 1 IN %s"
    cursor.execute(query, (values[:-1],))
    assert cursor.rowcount == 1
    with pytest.raises(pymssql.InterfaceError, match="2098.*2097"):
        cursor.execute(query, (values,))
    assert scalar(cursor, "SELECT %s", (1,)) == 1


@pytest.mark.slow
def test_query_timeout_is_reported_as_for_a_text_query():
    errors = []
    for server_side_params in (True, False):
        with _connection(server_side_params, timeout=1) as connection:
            with pytest.raises(pymssql.Error) as excinfo:
                connection.cursor().execute("WAITFOR DELAY '00:00:05'; SELECT %s", (1,))
            error = excinfo.value
            errors.append((type(error), error.number, error.args))
            assert not connection._conn.connected
    assert errors[0] == errors[1]


# --- Option ---------------------------------------------------------------------------

def test_default_is_off():
    # Not through a helper: those can turn the option on.
    with pymssql.connect(server=config.server, user=config.user, password=config.password,
                         database=config.database, port=config.port) as connection:
        assert connection.server_side_params is False
        assert not uses_rpc(connection.cursor())


def test_helpers_use_the_mode_of_the_test_run():
    """PYMSSQL_TEST_SERVER_SIDE_PARAMS=1 runs the suite with the option on."""
    expected = os.environ.get("PYMSSQL_TEST_SERVER_SIDE_PARAMS") == "1"
    with pymssqlconn() as connection:
        assert uses_rpc(connection.cursor()) == expected
    with mssqlconn() as connection:
        level = connection.execute_scalar("SELECT @@NESTLEVEL WHERE 1 = %s", (1,))
        assert (level > 0) == expected


def test_switch(conn):
    cur = conn.cursor()
    assert conn.server_side_params is True
    conn.server_side_params = False
    assert conn.server_side_params is False
    assert conn._conn.server_side_params is False
    assert not uses_rpc(cur)
    conn.server_side_params = True
    assert uses_rpc(cur)


def test_old_tds_version():
    with pytest.raises(pymssql.InterfaceError, match="7.2"):
        _connection(True, tds_version="7.1")
    with _connection(False, tds_version="7.1") as connection:
        with pytest.raises(pymssql.InterfaceError, match="7.2"):
            connection.server_side_params = True
        assert connection.server_side_params is False
        assert scalar(connection.cursor(), "SELECT %s", (1,)) == 1


def test_closed_connection():
    connection = _connection(True)
    low = connection._conn
    connection.close()
    with pytest.raises(pymssql.InterfaceError):
        connection.server_side_params = True
    with pytest.raises(pymssql.InterfaceError):
        connection.server_side_params
    with pytest.raises(_mssql.MSSQLDriverException):
        low.execute_scalar("SELECT %s", (1,))


def test_debug_queries(low, capsys):
    low.debug_queries = True
    low.execute_scalar("SELECT %s", ("secret",))
    text = capsys.readouterr().err
    assert text.startswith("#")
    assert text.endswith("#\n")
    assert "SELECT  @__p1 " in text
    assert "@__p1 nvarchar(4000)" in text
    assert "secret" in text


def test_wait_callback_is_called_once(low):
    calls = []
    _mssql.set_wait_callback(calls.append)
    try:
        low.execute_query("SELECT %s", (1,))
    finally:
        # It applies to the whole process.
        _mssql.set_wait_callback(None)
    assert len(calls) == 1


# --- lastrowid ------------------------------------------------------------------------

@pytest.fixture
def identity_table(cursor):
    """Create #i with an identity column and #plain without one."""
    cursor.execute("CREATE TABLE #i (id int IDENTITY(7, 1), v int)")
    cursor.execute("CREATE TABLE #plain (v int PRIMARY KEY)")


def _insert(cursor, value=1):
    cursor.execute("INSERT INTO #i (v) VALUES (%s)", (value,))


def test_lastrowid_insert(identity_table, cursor):
    _insert(cursor)
    assert cursor.lastrowid == 7
    assert isinstance(cursor.lastrowid, Decimal)
    assert cursor.rowcount == 1
    _insert(cursor)
    assert cursor.lastrowid == 8


def test_lastrowid_after_commit_keeps_it():
    with _connection(True, autocommit=False) as connection:
        cur = connection.cursor()
        cur.execute("CREATE TABLE #i (id int IDENTITY(7, 1), v int)")
        _insert(cur)
        connection.commit()
        assert cur.lastrowid == 7


@pytest.mark.parametrize("query", [
    "SELECT v FROM #i WHERE v = %s",
    "SELECT a.v FROM #i a INNER MERGE JOIN #i b ON a.v = b.v WHERE a.v <= %s",
    "SELECT a.v FROM #i a JOIN #i b ON a.v = b.v WHERE a.v <= %s OPTION (MERGE JOIN)",
    "SELECT a.v FROM #i a WHERE v = %s UNION SELECT 2 OPTION (MERGE\n UNION)",
    "SELECT %s AS [insert], 'MERGE' -- insert",
    "UPDATE #i SET v = %s",
])
def test_lastrowid_other_query_keeps_it(identity_table, cursor, query):
    _insert(cursor)
    cursor.execute(query, (1,))
    assert cursor.lastrowid == 7


def test_lastrowid_table_without_identity(identity_table, cursor):
    _insert(cursor)
    cursor.execute("INSERT INTO #plain VALUES (%s)", (1,))
    assert cursor.lastrowid is None


def test_lastrowid_several_rows(identity_table, cursor):
    cursor.execute("INSERT INTO #i (v) VALUES (%s), (%s), (%s)", (1, 2, 3))
    assert cursor.rowcount == 3
    assert cursor.lastrowid == 9


def test_lastrowid_update_keeps_the_row_counts(identity_table, cursor):
    cursor.execute("INSERT INTO #i (v) VALUES (%s), (%s), (%s)", (1, 2, 3))
    cursor.execute("UPDATE #i SET v = %s", (0,))
    assert cursor.rowcount == 3
    assert scalar(cursor, "SELECT @@ROWCOUNT") == 3


def test_lastrowid_merge(identity_table, cursor):
    cursor.execute("MERGE #i AS t USING (SELECT %s AS v) AS s ON t.v = s.v "
                   "WHEN NOT MATCHED THEN INSERT (v) VALUES (s.v);", (5,))
    assert cursor.rowcount == 1
    assert cursor.lastrowid == 7


def test_lastrowid_trigger(identity_table, cursor):
    name = f"params_{uuid.uuid4().hex}"
    cursor.execute(f"CREATE TABLE {name} (id int IDENTITY(7, 1), v int)")
    try:
        cursor.execute(f"CREATE TABLE {name}_log (id int IDENTITY(500, 1), v int)")
        cursor.execute(f"CREATE TRIGGER {name}_trigger ON {name} AFTER INSERT AS "
                       f"INSERT INTO {name}_log SELECT v FROM inserted")
        cursor.execute(f"INSERT INTO {name} (v) VALUES (%s)", (1,))
        assert cursor.rowcount == 1
        assert cursor.lastrowid == 7
    finally:
        cursor.execute(f"DROP TABLE {name}")
        cursor.execute(f"DROP TABLE IF EXISTS {name}_log")


def test_lastrowid_output_clause(identity_table, cursor):
    cursor.execute("INSERT INTO #i (v) OUTPUT inserted.id VALUES (%s)", (1,))
    assert cursor.fetchone() == (7,)
    assert cursor.lastrowid == 7


@pytest.mark.parametrize("fetch", ["fetchone", "fetchall"])
@pytest.mark.parametrize("then", ["commit", "execute", "executemany", "callproc"])
def test_lastrowid_output_clause_after_another_request(fetch, then):
    """The server sends the id after the rows, so it is read before the next request."""
    with _connection(True, autocommit=False) as connection:
        cur = connection.cursor()
        cur.execute("CREATE TABLE #i (id int IDENTITY(7, 1), v int)")
        cur.execute("INSERT INTO #i (v) OUTPUT inserted.id VALUES (%s)", (1,))
        assert getattr(cur, fetch)() in ((7,), [(7,)])
        if then == "commit":
            connection.commit()
        elif then == "execute":
            cur.execute("SELECT 1")
        elif then == "executemany":
            cur.executemany("SELECT %s", [(1,), (2,)], batch_size=2)
        else:
            cur.callproc("sp_executesql", ("SELECT 1",))
        assert cur.lastrowid == 7


def test_lastrowid_unread_error_does_not_reach_the_next_query(identity_table, cursor):
    cursor.execute("INSERT INTO #i (v) OUTPUT inserted.id VALUES (%s); SELECT 1 / 0", (1,))
    assert cursor.fetchall() == [(7,)]
    cursor.callproc("sp_executesql", ("SELECT 5",))
    assert cursor.fetchall() == [(5,)]


@pytest.mark.slow
def test_lastrowid_timeout_before_the_next_query():
    with _connection(True, timeout=1) as connection:
        cur = connection.cursor()
        cur.execute("CREATE TABLE #i (id int IDENTITY(7, 1), v int)")
        # NOWAIT makes the server send the row before it waits.
        cur.execute("INSERT INTO #i (v) OUTPUT inserted.id VALUES (%s);"
                    "RAISERROR('', 0, 1) WITH NOWAIT; WAITFOR DELAY '00:00:05'", (1,))
        assert cur.fetchone() == (7,)
        with pytest.raises(pymssql.OperationalError):
            cur.execute("SELECT 1")
        assert not connection._conn.connected


def test_lastrowid_query_that_ends_in_a_comment(identity_table, cursor):
    cursor.execute("INSERT INTO #i (v) VALUES (%s) -- comment", (1,))
    assert cursor.lastrowid == 7


def test_lastrowid_unterminated_literal(identity_table, cursor):
    with pytest.raises(pymssql.Error) as excinfo:
        cursor.execute("INSERT INTO #i (v) VALUES (%s) 'open", (1,))
    assert excinfo.value.number == 105


def test_lastrowid_text_insert_after_one_with_parameters(identity_table, cursor):
    _insert(cursor)
    cursor.execute("INSERT INTO #i (v) VALUES (1)")
    assert cursor.lastrowid == 8


def test_lastrowid_insert_with_parameters_after_a_text_one(identity_table, cursor):
    cursor.execute("INSERT INTO #i (v) VALUES (1)")
    _insert(cursor)
    assert cursor.lastrowid == 8


def test_lastrowid_identity_after_execute_non_query(identity_table, low):
    low.execute_non_query("INSERT INTO #i (v) VALUES (%s), (%s)", (1, 2))
    assert low.rows_affected == 2
    assert low.identity == 8


@pytest.mark.parametrize("query, number", [
    ("INSERT INTO #plain VALUES (%s)", 2627),
    ("INSERT INTO #plain VALUES (CAST('x' + CAST(%s AS varchar) AS int))", 245),
])
def test_lastrowid_failed_insert(identity_table, cursor, query, number):
    cursor.execute("INSERT INTO #plain VALUES (%s)", (1,))
    with pytest.raises(pymssql.Error) as excinfo:
        cursor.execute(query, (1,))
    assert excinfo.value.number == number
    assert cursor.lastrowid is None


def test_lastrowid_error_in_a_later_result(identity_table, cursor):
    """Reading the id reads the remaining results, which can contain an error."""
    cursor.execute("INSERT INTO #i (v) OUTPUT inserted.id VALUES (%s); SELECT 1 / 0", (1,))
    with pytest.raises(pymssql.OperationalError) as excinfo:
        cursor.lastrowid
    assert excinfo.value.number == 8134
    assert isinstance(excinfo.value.__cause__, _mssql.MSSQLDatabaseException)
    # The server has inserted the row and still sends its id.
    assert cursor.lastrowid == 7


def test_lastrowid_procedure_call_does_not_replace_it(identity_table, cursor):
    """The output value of the procedure is not taken for the id."""
    cursor.execute("CREATE PROCEDURE #p @out int OUTPUT AS SET @out = 99")
    cursor.execute("INSERT INTO #i (v) OUTPUT inserted.id VALUES (%s), (%s)", (1, 2))
    assert cursor.callproc("#p", (pymssql.output(int),)) == (99,)
    assert cursor.lastrowid is None


def test_lastrowid_bulk_copy(identity_table, conn, cursor):
    _insert(cursor)
    cursor.execute("CREATE TABLE #bulk (id int IDENTITY(100, 1), v int)")
    conn.bulk_copy("#bulk", [(1,), (2,)], column_ids=[2])
    assert cursor.lastrowid == 101


@pytest.mark.parametrize("server_side_params", [True, False])
@pytest.mark.parametrize("closed", ["cursor", "connection"])
def test_lastrowid_after_close(server_side_params, closed):
    """With a closed cursor this used to crash the interpreter."""
    connection = _connection(server_side_params)
    try:
        cur = connection.cursor()
        (cur if closed == "cursor" else connection).close()
        with pytest.raises(pymssql.InterfaceError, match="closed"):
            cur.lastrowid
    finally:
        connection.close()


def test_lastrowid_closed_connection(identity_table, low):
    low.execute_non_query("INSERT INTO #i (v) VALUES (%s)", (1,))
    low.close()
    with pytest.raises(_mssql.MSSQLDriverException):
        low.identity


# --- executemany ----------------------------------------------------------------------

@pytest.fixture
def many_table(cursor):
    cursor.execute("CREATE TABLE #m (id int IDENTITY, a int, b nvarchar(200), level int)")


MANY = "INSERT INTO #m (a, b, level) SELECT %s, %s, @@NESTLEVEL"


def _many_rows(cursor):
    cursor.execute("SELECT a, b FROM #m ORDER BY id")
    return cursor.fetchall()


def _levels(cursor):
    cursor.execute("SELECT DISTINCT level FROM #m")
    return [level for level, in cursor.fetchall()]


@pytest.mark.parametrize("batch_size", [
    pytest.param(1, marks=pytest.mark.slow), 100,
    pytest.param(2000, marks=pytest.mark.slow)])
def test_executemany(many_table, cursor, batch_size):
    """Batches of 2000 rows need too many parameters and are split."""
    rows = [(n, f"row {n}") for n in range(5000)]
    cursor.executemany(MANY, rows, batch_size=batch_size)
    assert _many_rows(cursor) == rows
    assert 0 not in _levels(cursor)
    assert cursor.lastrowid == 5000


@pytest.mark.parametrize("batch_size", [2, 3, 10])
@pytest.mark.parametrize("end", ["", ";", " -- comment"])
def test_executemany_values(many_table, cursor, batch_size, end):
    rows = [(1, "it's"), (2, "a\nINSERT INTO #m (a) VALUES (9) --"), (None, "'; SELECT 1 --"),
            (3, None), (4, ""), (5, "a\0b"), (None, None)]
    cursor.executemany(MANY + end, rows, batch_size=batch_size)
    assert _many_rows(cursor) == rows


def test_executemany_with_dicts(many_table, cursor):
    query = "INSERT INTO #m (a, b, level) SELECT %(a)s, %(b)s, @@NESTLEVEL + %(a)s - %(a)s"
    cursor.executemany(query, [{"a": n, "b": str(n)} for n in range(5)], batch_size=2)
    assert _many_rows(cursor) == [(n, str(n)) for n in range(5)]
    assert 0 not in _levels(cursor)


@pytest.mark.parametrize("batch_size", [1, 10])
def test_executemany_with_an_unterminated_query(many_table, cursor, batch_size):
    with pytest.raises((pymssql.Error, _mssql.MSSQLDatabaseException)) as excinfo:
        cursor.executemany("SELECT %s, 'open", [(1,), ("; INSERT INTO #m (a) VALUES (1) --",)],
                           batch_size=batch_size)
    assert excinfo.value.number == 105
    assert _many_rows(cursor) == []


def test_executemany_without_placeholders_is_a_batch(cursor):
    """In a procedure call the setting would end with the call."""
    cursor.executemany("SET LOCK_TIMEOUT 1234 -- %(a)s", [{}, {}, {}], batch_size=2)
    assert scalar(cursor, "SELECT @@LOCK_TIMEOUT") == 1234


def test_executemany_without_rows(many_table, cursor):
    cursor.executemany(MANY, [], batch_size=10)
    assert _many_rows(cursor) == []


def test_executemany_splits_batches_by_size(many_table, low, cursor, capsys):
    low.max_query_size = 3000
    low.debug_queries = True
    rows = [(n, "x" * 200) for n in range(50)]
    cursor.executemany(MANY, rows, batch_size=1000)
    low.debug_queries = False
    assert _many_rows(cursor) == rows
    calls = capsys.readouterr().err.count("@__p1 int = ")
    assert 5 <= calls <= 10


def test_executemany_sends_a_row_above_the_size_alone(many_table, low, cursor):
    low.max_query_size = 50
    rows = [(n, "x" * 200) for n in range(3)]
    cursor.executemany(MANY, rows, batch_size=1000)
    assert _many_rows(cursor) == rows


def test_executemany_error_in_the_last_batch(cursor):
    cursor.execute("CREATE TABLE #u (v int PRIMARY KEY)")
    with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
        cursor.executemany("INSERT INTO #u VALUES (%s)",
                           [(1,), (2,), (3,), (4,), (1,)], batch_size=2)
    assert excinfo.value.number == 2627
    assert scalar(cursor, "SELECT COUNT(*) FROM #u WHERE v > %s", (0,)) == 4


def test_executemany_error_in_the_first_batch_stops(cursor):
    cursor.execute("CREATE TABLE #u (v int PRIMARY KEY)")
    with pytest.raises(_mssql.MSSQLDatabaseException):
        cursor.executemany("INSERT INTO #u VALUES (%s)",
                           [(1,), (1,), (3,), (4,)], batch_size=2)
    assert scalar(cursor, "SELECT COUNT(*) FROM #u WHERE v > %s", (1,)) == 0


def test_executemany_results_of_the_last_batch(cursor):
    cursor.executemany("SELECT %s", [(n,) for n in range(5)], batch_size=2)
    assert cursor.fetchall() == [(4,)]
    assert cursor.nextset() is None


@pytest.mark.parametrize("rows", [
    [(tuple(range(2099)),)],
    [((1,),), (tuple(range(2099)),)],
])
def test_executemany_with_too_many_parameters_in_a_row(cursor, rows):
    with pytest.raises(pymssql.InterfaceError, match="2099"):
        cursor.executemany("SELECT 1 WHERE 1 IN %s", rows, batch_size=10)
    assert scalar(cursor, "SELECT %s", (1,)) == 1


def test_executemany_binds_each_row_once(cursor):
    """A row that starts a new batch because the last one is full is not bound twice."""
    reads = []

    class Row(tuple):
        def __getitem__(self, index):
            reads.append(tuple(self))
            return tuple.__getitem__(self, index)

    cursor.executemany("SELECT %s", [Row((n,)) for n in range(7)], batch_size=2)
    assert reads == [(n,) for n in range(7)]
    assert cursor.fetchall() == [(6,)]
