"""callproc() accepts the types that execute() accepts, or raises a clear error."""

import datetime
import enum
import uuid
from decimal import Decimal

import pymssql
import pytest
from pymssql import _mssql, output

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

TIME = datetime.time(1, 2, 3, 456789)
UUID = uuid.UUID("14cf216a-ce44-42e6-abe0-d9be790c4d4b")


class Number(enum.IntEnum):
    FIVE = 5


class Text(str):
    def encode(self, *args):
        raise AssertionError("must not be called")


class TextEnum(str, enum.Enum):
    VALUE = "abc"


class Float(float):
    pass


class Bytes(bytes):
    pass


class DecimalSubclass(Decimal):
    pass


class DateTime(datetime.datetime):
    pass


class Time(datetime.time):
    pass


@pytest.fixture(params=[None, "7.2", "7.1"])
def conn(request):
    with pymssqlconn(tds_version=request.param, autocommit=True,
                     server_side_params=False) as connection:
        yield connection


@pytest.fixture
def default_conn():
    with pymssqlconn(autocommit=True) as connection:
        yield connection


def received(conn, sql_type, value):
    """Return a parameter as the text that the procedure sees."""
    # Style 1 writes binary values in hexadecimal, 121 dates in ISO format.
    style = 1 if "binary" in sql_type else 3 if sql_type == "float" else 121
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @p {sql_type} AS SELECT CONVERT(varchar(60), @p, {style})")
    try:
        cursor.callproc("#p", (value,))
        assert cursor.proc_params[0] is value
        return cursor.fetchone()[0]
    finally:
        cursor.execute("DROP PROCEDURE #p")


@pytest.mark.parametrize("sql_type, value, expected", [
    ("time", TIME, "01:02:03.4567890"),
    ("time", Time(1, 2), "01:02:00.0000000"),
    ("datetime", datetime.time(1, 2, 3), "1900-01-01 01:02:03.000"),
    ("uniqueidentifier", UUID, str(UUID).upper()),
    ("varchar(36)", UUID, str(UUID).upper()),
    ("int", Number.FIVE, "5"),
    ("nvarchar(9)", Text("abc"), "abc"),
    ("nvarchar(9)", TextEnum.VALUE, "abc"),
    ("varbinary(9)", Bytes(b"abc"), "0x616263"),
    ("decimal(9,2)", DecimalSubclass("1.5"), "1.50"),
    ("float", Float(1.5), "1.5000000000000000e+000"),
    ("datetime2", DateTime(2024, 5, 6, 10, 20), "2024-05-06 10:20:00.0000000"),
    ("datetime2", _mssql.datetime2(2024, 5, 6, 1, 2, 3, 123456), "2024-05-06 01:02:03.1234560"),
], ids=repr)
def test_accepted(conn, sql_type, value, expected):
    assert received(conn, sql_type, value) == expected


def test_time_with_microseconds_for_datetime(default_conn):
    assert received(default_conn, "datetime", TIME) == "1900-01-01 01:02:03.457"


def test_time_with_time_zone(conn):
    with pytest.raises(TypeError, match="time zone"):
        received(conn, "time", TIME.replace(tzinfo=datetime.timezone.utc))
    assert received(conn, "int", 1) == "1"


@pytest.mark.parametrize("value", [
    2**63 - 1, -2**63, 2**63, -2**63 - 1, 10**38 - 1, -10**38 + 1])
def test_large_int(conn, value):
    assert received(conn, "decimal(38,0)", value) == str(value)


@pytest.mark.parametrize("value", [10**38, -10**38])
def test_too_large_int(conn, value):
    with pytest.raises(pymssql.InterfaceError, match="38 digits"):
        received(conn, "decimal(38,0)", value)
    assert received(conn, "int", 1) == "1"


def test_large_int_output(conn):
    conn.cursor().execute("CREATE PROCEDURE #p @p decimal(38,0) OUTPUT AS SET @p = @p + 1")
    with pytest.raises(pymssql.InterfaceError, match="64 bits"):
        conn.cursor().callproc("#p", (output(int, 2**63),))
    parameter = output(Decimal, Decimal(2**63))
    assert conn.cursor().callproc("#p", (parameter,)) == (2**63 + 1,)


def test_bind_large_int(default_conn):
    default_conn.cursor().execute("CREATE PROCEDURE #p @p bigint AS SELECT @p")
    proc = default_conn._conn.init_procedure("#p")
    with pytest.raises(_mssql.MSSQLDriverException, match="64 bits"):
        proc.bind(2**63, _mssql.SQLINT8)


@pytest.mark.parametrize("value, dbtype, message", [
    (TIME.replace(tzinfo=datetime.timezone.utc), _mssql.SQLTIME, "time zone"),
    (str(UUID), _mssql.SQLUUID, "uuid.UUID")])
def test_bind_wrong_value(conn, value, dbtype, message):
    proc = conn._conn.init_procedure("#p")
    with pytest.raises(TypeError, match=message):
        proc.bind(value, dbtype)


@pytest.mark.parametrize("param_type, sql_type, value", [
    (datetime.time, "time", TIME), (Time, "time", TIME),
    (uuid.UUID, "uniqueidentifier", UUID), (Number, "int", 5), (Text, "nvarchar(9)", "abc")])
def test_output(conn, param_type, sql_type, value):
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @i {sql_type}, @o {sql_type} OUTPUT, @n int OUTPUT AS "
                   "SELECT @n = IIF(@o IS NULL, 1, 0), @o = ISNULL(@o, @i)")
    expected = value
    if sql_type == "time" and conn._conn.tds_version < 7.3:
        expected = "01:02:03.4567890"
    for start, was_null in ((None, 1), (value, 0)):
        result = cursor.callproc("#p", (value, output(param_type, start), output(int)))
        assert result == (value, expected, was_null)


@pytest.mark.parametrize("sql_type", ["binary(4)", "varbinary(9)", "varbinary(max)", "image"])
def test_none_for_binary(conn, sql_type):
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @p {sql_type} AS SELECT IIF(@p IS NULL, 1, 0)")
    with pytest.raises(pymssql.DatabaseError, match=r"execute\('EXEC") as excinfo:
        cursor.callproc("#p", (None,))
    assert excinfo.value.number in (206, 257)
    # The advice works.
    cursor.execute("EXEC #p %s", (None,))
    assert cursor.fetchall() == [(1,)]


def test_advice_does_not_blame_none(default_conn):
    """The parameter that the server refuses can be another one than the None."""
    cursor = default_conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @a int, @b xml AS SELECT 1")
    with pytest.raises(pymssql.DatabaseError, match="If the error is about") as excinfo:
        cursor.callproc("#p", (None, datetime.date(2024, 5, 6)))
    assert excinfo.value.number == 206


def test_no_advice_for_errors_inside_the_procedure(conn):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @p int AS EXEC('DECLARE @b varbinary(9), @c nvarchar(9); "
                   "SET @b = @c')")
    with pytest.raises(pymssql.DatabaseError) as excinfo:
        cursor.callproc("#p", (None,))
    assert excinfo.value.number == 257
    assert "callproc()" not in excinfo.value.args[1]


def test_unsupported_type(conn):
    with pytest.raises(pymssql.InterfaceError, match="complex"):
        received(conn, "int", 1j)


@pytest.mark.parametrize("param_type", ["int", 5, None])
def test_output_without_a_type(default_conn, param_type):
    """The error does not show the value, which may be private."""
    message = f"must be a Python type, e.g. int, not a value of type {type(param_type).__name__}$"
    with pytest.raises(pymssql.InterfaceError, match=message):
        default_conn.cursor().callproc("#p", (output(param_type),))
    assert received(default_conn, "int", 1) == "1"


@pytest.mark.parametrize("value", [Number.FIVE, UUID, Text("abc")], ids=repr)
def test_bulk_copy_stays_strict(default_conn, value):
    """bulk_copy() does not convert values, so it still refuses these types."""
    default_conn.cursor().execute("CREATE TABLE #t (c nvarchar(40))")
    with pytest.raises(_mssql.MSSQLDriverException, match="database type"):
        default_conn.bulk_copy("#t", [(value,)])


def test_bulk_copy_large_int(default_conn):
    default_conn.cursor().execute("CREATE TABLE #t (c decimal(38,0))")
    with pytest.raises(_mssql.MSSQLDriverException, match="64 bits"):
        default_conn.bulk_copy("#t", [(2**63,)])
