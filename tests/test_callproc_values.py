"""callproc() passes values unchanged, or raises.

Dates were sent as text without the time zone and the microseconds, strings were cut at the
first NUL character, and empty results were returned as None.
"""

import datetime

import pymssql
import pytest
from pymssql import _mssql, output

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

VALUE = datetime.datetime(2024, 5, 6, 10, 20, 1, 123456)


def offset(minutes):
    return datetime.timezone(datetime.timedelta(minutes=minutes))


@pytest.fixture(params=[None, "7.2", "7.1"])
def conn(request):
    # TDS 7.1 does not support server_side_params, and callproc() does not use them.
    with pymssqlconn(tds_version=request.param, autocommit=True,
                     server_side_params=False) as connection:
        yield connection


@pytest.fixture
def default_conn():
    """A connection with the default TDS version, which has the date types of TDS 7.3."""
    with pymssqlconn(autocommit=True) as connection:
        yield connection


def received(conn, sql_type, value):
    """Return a parameter as the text that the procedure sees."""
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @p {sql_type} AS SELECT CONVERT(varchar(60), @p, 121)")
    try:
        cursor.callproc("#p", (value,))
        return cursor.fetchone()[0]
    finally:
        cursor.execute("DROP PROCEDURE #p")


@pytest.mark.parametrize("minutes, text", [
    (300, "+05:00"), (-210, "-03:30"), (0, "+00:00"), (840, "+14:00"), (-840, "-14:00")])
def test_time_zone(conn, minutes, text):
    value = VALUE.replace(tzinfo=offset(minutes))
    assert received(conn, "datetimeoffset", value) == f"2024-05-06 10:20:01.1234560 {text}"


@pytest.mark.parametrize("value", [
    VALUE.replace(tzinfo=offset(841)),
    VALUE.replace(tzinfo=offset(0.5)),
    datetime.datetime.min.replace(tzinfo=offset(60)),
    datetime.datetime.max.replace(tzinfo=offset(-60)),
])
def test_unsupported_time_zone(conn, value):
    # Before TDS 7.3 the value is sent as text, and the server may be the one to refuse it.
    text_is_sent = conn._conn.tds_version < 7.3
    with pytest.raises((ValueError, pymssql.DatabaseError) if text_is_sent else ValueError):
        received(conn, "datetimeoffset", value)
    # The connection can still be used.
    assert received(conn, "int", 1) == "1"


@pytest.mark.parametrize("value", [VALUE, datetime.datetime.min, datetime.datetime.max])
def test_microseconds(conn, value):
    assert received(conn, "datetime2", value) == value.isoformat(" ", "microseconds") + "0"


@pytest.mark.parametrize("setting", ["DATEFORMAT mdy", "DATEFORMAT dmy", "DATEFORMAT ydm",
                                     "LANGUAGE French"])
@pytest.mark.parametrize("sql_type", ["datetime", "smalldatetime", "datetime2", "date"])
def test_date_format(conn, setting, sql_type):
    conn.cursor().execute(f"SET {setting}")
    for value in (VALUE.replace(microsecond=120000), VALUE.date()):
        assert received(conn, sql_type, value)[:10] == "2024-05-06"


@pytest.mark.parametrize("sql_type, expected", [
    ("datetime", "2024-05-06 10:20:01.123"), ("smalldatetime", "2024-05-06 10:20:00.000")])
@pytest.mark.parametrize("use_datetime2", [False, True])
def test_microseconds_to_datetime(sql_type, expected, use_datetime2):
    with pymssqlconn(use_datetime2=use_datetime2) as conn:
        assert received(conn, sql_type, VALUE) == expected


def test_datetime_before_tds_7_3():
    """Text with microseconds or a time zone does not fit in DATETIME, so it must raise."""
    with pymssqlconn(tds_version="7.2", autocommit=True) as conn:
        for value in (VALUE, VALUE.replace(microsecond=0, tzinfo=offset(300))):
            with pytest.raises(pymssql.DatabaseError) as excinfo:
                received(conn, "datetime", value)
            assert excinfo.value.args[0] == 8114
        # An offset of zero is not sent.
        value = VALUE.replace(microsecond=0, tzinfo=offset(0))
        assert received(conn, "datetime", value) == "2024-05-06 10:20:01.000"
        # A date must not become a number either.
        with pytest.raises(pymssql.DatabaseError):
            received(conn, "int", VALUE.date())


@pytest.mark.parametrize("value", [VALUE, VALUE.replace(tzinfo=offset(300)), VALUE.date()])
def test_date_output_with_value(default_conn, value):
    sql_type = "datetimeoffset" if getattr(value, "tzinfo", None) else "datetime2"
    param_type = type(value)
    cursor = default_conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @p {sql_type} OUTPUT AS SET @p = DATEADD(day, 1, @p)")
    result, = cursor.callproc("#p", (output(param_type, value),))
    assert type(result) is param_type
    assert result == value + datetime.timedelta(days=1)
    if param_type is datetime.datetime:
        assert result.utcoffset() == value.utcoffset()


@pytest.mark.parametrize("value", [
    "a\0b", "\0", "\0a", "a\0", "é\0测", "x\0" * 1900, "x\0" * 2100, "é\0" * 2100])
def test_nul_characters(conn, value):
    if conn._conn.tds_version < 7.2 and len(value) > 4000:
        pytest.skip("needs an output parameter that is longer than TDS 7.1 supports")
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @i nvarchar(max), @o nvarchar(max) OUTPUT AS "
                   "SELECT @i, @o")
    cursor.callproc("#p", (value, output(str, value)))
    assert cursor.fetchall() == [(value, value)]
    assert cursor.nextset() is None
    assert cursor.proc_params == (value, value)


@pytest.mark.parametrize("dbtype", [_mssql.SQLCHAR, _mssql.SQLVARCHAR, _mssql.SQLTEXT])
def test_bind_nul_characters(conn, dbtype):
    conn.cursor().execute("CREATE PROCEDURE #p @p varchar(10) AS SELECT DATALENGTH(@p)")
    proc = conn._conn.init_procedure("#p")
    proc.bind("a\0b", dbtype)
    proc.execute()
    assert [row[0] for row in conn._conn] == [3]


@pytest.mark.parametrize("sql_type, empty", [
    ("varchar(10)", ""), ("nvarchar(10)", ""), ("varchar(max)", ""), ("nvarchar(max)", ""),
    ("varbinary(10)", b""), ("varbinary(max)", b"")])
def test_empty_results(conn, sql_type, empty):
    param_type = type(empty)
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #empty @p {sql_type} OUTPUT AS SET @p = CAST('' AS varchar)"
                   if param_type is str else
                   f"CREATE PROCEDURE #empty @p {sql_type} OUTPUT AS SET @p = 0x")
    cursor.execute(f"CREATE PROCEDURE #null @p {sql_type} OUTPUT AS SET @p = NULL")
    values = [None, empty + (b"x" if param_type is bytes else "x")]
    if "max" in sql_type and conn._conn.tds_version >= 7.2:
        values.append(values[1] * 9000)  # sent as NTEXT or IMAGE
    for value in values:
        assert cursor.callproc("#empty", (output(param_type, value),)) == (empty,)
        assert cursor.callproc("#null", (output(param_type, value),)) == (None,)
