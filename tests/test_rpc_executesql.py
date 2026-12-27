"""How DB-Library and SQL Server run sp_executesql; server-side parameters rely on it.

These tests describe FreeTDS and the server, not pymssql: they call sp_executesql with
callproc(). Two rules of FreeTDS shape the design of server-side parameters:

* dbrpcparam() sends a value of length 0 as NULL, so an empty string cannot be sent;
* dbrpcsend() can send only one call per request, so executemany() has to join the
  statements of a batch into one call.
"""

import logging
import uuid
from decimal import Decimal

import pymssql
import pytest

from .helpers import pymssqlconn

log = logging.getLogger(__name__)

pytestmark = pytest.mark.mssql_server_required

CAPTURE = ";SET NOCOUNT ON;SET @id=SCOPE_IDENTITY()"


@pytest.fixture
def cursor():
    connection = pymssqlconn(autocommit=True)
    try:
        yield connection.cursor()
    finally:
        connection.close()


def call(cursor, statement, declaration=None, *values):
    """Run sp_executesql; return all rows, the first rowcount and the parameters."""
    log.debug("sp_executesql: statement of %d characters, %d values",
              len(statement), len(values))
    parameters = (statement,) if declaration is None else (statement, declaration, *values)
    cursor.callproc("sp_executesql", parameters)
    rowcount = cursor.rowcount
    rows = []
    while True:
        if cursor.description:
            rows += cursor.fetchall()
        if not cursor.nextset():
            break
    return rows, rowcount, cursor.proc_params


def number(excinfo):
    """Return the number of the server error."""
    return excinfo.value.args[0]


def scalar(cursor, query):
    cursor.execute(query)
    return cursor.fetchone()[0]


@pytest.fixture
def identity_table(cursor):
    cursor.execute("CREATE TABLE #t (id int IDENTITY(7, 1), v int)")
    return "#t"


def test_empty_string_arrives_as_null(cursor):
    rows, _, _ = call(cursor, "SELECT IIF(@p IS NULL, 1, 0)", "@p nvarchar(10)", "")
    assert rows == [(1,)]


def test_long_varchar_statement_is_rejected(cursor):
    """FreeTDS sends an ASCII string above 4000 bytes as VARCHAR."""
    with pytest.raises(pymssql.DatabaseError) as excinfo:
        call(cursor, "SELECT 1 --" + "x" * 4000)
    assert number(excinfo) == 214


def test_decimal_as_text_is_exact(cursor):
    value = "0.12345678901234567890123456789012345678"
    rows, _, _ = call(cursor, "SELECT @p", "@p decimal(38,38)", value)
    assert str(rows[0][0]) == value


def test_scientific_notation_is_no_decimal(cursor):
    with pytest.raises(pymssql.DatabaseError) as excinfo:
        call(cursor, "SELECT @p", "@p decimal(38,0)", "1E+5")
    assert number(excinfo) == 8114


def test_nvarchar_null_does_not_fit_varbinary(cursor):
    cursor.execute("CREATE TABLE #b (v varbinary(10))")
    with pytest.raises(pymssql.DatabaseError) as excinfo:
        call(cursor, "INSERT INTO #b VALUES (@p)", "@p nvarchar(10)", None)
    assert number(excinfo) == 257


def test_scope_identity_is_null_in_the_next_batch(cursor, identity_table):
    call(cursor, "INSERT INTO #t VALUES (@p)", "@p int", 1)
    assert scalar(cursor, "SELECT SCOPE_IDENTITY()") is None


def test_scope_identity_keeps_the_id_of_an_earlier_text_insert(cursor, identity_table):
    cursor.execute("INSERT INTO #t VALUES (1)")
    call(cursor, "INSERT INTO #t VALUES (@p)", "@p int", 1)
    assert scalar(cursor, "SELECT SCOPE_IDENTITY()") == 7
    assert scalar(cursor, "SELECT MAX(id) FROM #t") == 8


@pytest.mark.parametrize("suffix, expected", [
    (";SET @id=SCOPE_IDENTITY()", 1),
    (CAPTURE, 3),
])
def test_capture_and_rowcount_of_an_update(cursor, identity_table, suffix, expected):
    cursor.execute("INSERT INTO #t VALUES (1), (2), (3)")
    _, rowcount, _ = call(cursor, "UPDATE #t SET v = @p" + suffix,
                          "@p int, @id numeric(38,0) output", 5, pymssql.output(Decimal))
    assert rowcount == expected


def test_captured_id_with_a_trigger_is_that_of_the_target(cursor):
    name = f"rpc_{uuid.uuid4().hex}"
    cursor.execute(f"CREATE TABLE {name} (id int IDENTITY(7, 1), v int)")
    try:
        cursor.execute(f"CREATE TABLE {name}_log (id int IDENTITY(500, 1), v int)")
        cursor.execute(f"CREATE TRIGGER {name}_trigger ON {name} AFTER INSERT AS "
                       f"INSERT INTO {name}_log SELECT v FROM inserted")
        _, rowcount, params = call(
            cursor, f"INSERT INTO {name} VALUES (@p)" + CAPTURE,
            "@p int, @id numeric(38,0) output", 1, pymssql.output(Decimal))
        assert params[-1] == 7
        assert rowcount == 1
        assert scalar(cursor, f"SELECT id FROM {name}_log") == 500
    finally:
        cursor.execute(f"DROP TABLE {name}")
        cursor.execute(f"DROP TABLE IF EXISTS {name}_log")


def test_output_inserted_returns_the_id(cursor, identity_table):
    rows, _, _ = call(cursor, "INSERT INTO #t OUTPUT inserted.id VALUES (@p)", "@p int", 1)
    assert rows == [(7,)]


def _call_with_parameters(cursor, count):
    # The non-ASCII comment makes FreeTDS send the declaration as NVARCHAR.
    declaration = ",".join(f"@p{n} int" for n in range(count)) + " /* \u20ac */"
    return call(cursor, f"SELECT @p0 + @p{count - 1}", declaration, *range(count))


def test_largest_number_of_parameters(cursor):
    rows, _, _ = _call_with_parameters(cursor, 2098)
    assert rows == [(2097,)]


def test_too_many_parameters(cursor):
    with pytest.raises(pymssql.DatabaseError) as excinfo:
        _call_with_parameters(cursor, 2099)
    assert number(excinfo) == 8003


def test_temp_table_ends_with_the_call(cursor):
    call(cursor, "CREATE TABLE #inner (v int)")
    assert scalar(cursor, "SELECT OBJECT_ID('tempdb..#inner')") is None


def test_use_stays_in_effect(cursor):
    """Unlike USE in sp_executesql run from SQL text, which ends with the call."""
    call(cursor, "USE master")
    assert scalar(cursor, "SELECT DB_NAME()") == "master"


def test_set_ends_with_the_call(cursor):
    rows, _, _ = call(cursor, "SET LOCK_TIMEOUT 1234; SELECT @@LOCK_TIMEOUT")
    assert rows == [(1234,)]
    assert scalar(cursor, "SELECT @@LOCK_TIMEOUT") == -1
