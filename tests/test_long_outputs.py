"""Long values and results of output parameters.

FreeTDS copies the input value to a buffer sized for the result, by default 255
characters. Longer values overwrote memory, and longer results were cut.
"""

import pymssql
import pytest
from pymssql import _mssql, output

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

LENGTHS = [255, 256, 600, 2001, 2667, 4000, 4001, 8000, 8001, 20000]


@pytest.fixture(params=[None, "7.2", "7.1"])
def conn(request):
    # TDS 7.1 does not support server_side_params, and callproc() does not use them.
    with pymssqlconn(tds_version=request.param, autocommit=True,
                     server_side_params=False) as connection:
        yield connection


def check_value(conn, value, fits_before_tds_7_2):
    """Pass a value through an output parameter; the server and the result must have it."""
    cursor = conn.cursor()
    if conn._conn.tds_version < 7.2 and not fits_before_tds_7_2:
        with pytest.raises(pymssql.InterfaceError, match="too long"):
            cursor.callproc("#p", (output(type(value), value),))
        return
    cursor.callproc("#p", (output(type(value), value),))
    assert cursor.fetchall() == [(value,)]
    assert cursor.nextset() is None
    assert cursor.proc_params == (value,)


@pytest.mark.parametrize("char", ["x", "é", "测", "😀"])
def test_long_text_value(conn, char):
    conn.cursor().execute("CREATE PROCEDURE #p @p nvarchar(max) OUTPUT AS SELECT @p")
    for length in LENGTHS:
        value = char * length
        # Before TDS 7.2 only ASCII text can be longer than 4000 characters.
        fits = len(value.encode()) <= 8000 and (
            char.isascii() or len(value.encode("utf-16-le")) <= 8000)
        check_value(conn, value, fits)


def test_long_binary_value(conn):
    conn.cursor().execute("CREATE PROCEDURE #p @p varbinary(max) OUTPUT AS SELECT @p")
    for length in LENGTHS:
        value = b"\0x" * (length // 2)
        check_value(conn, value, len(value) <= 8000)


@pytest.mark.parametrize("param_type, sql_type, sql, expected", [
    (str, "nvarchar(4000)", "REPLICATE(N'测', 4000)", "测" * 4000),
    (str, "nvarchar(max)", "REPLICATE(CAST(N'x' AS nvarchar(max)), 5000)", "x" * 4000),
    (bytes, "varbinary(8000)", "CAST(REPLICATE('x', 8000) AS varbinary(8000))", b"x" * 8000),
    (bytes, "varbinary(max)",
     "CAST(REPLICATE(CAST('x' AS varchar(max)), 9000) AS varbinary(max))", b"x" * 8000),
], ids=["nvarchar", "nvarchar(max)", "varbinary", "varbinary(max)"])
def test_long_result(conn, param_type, sql_type, sql, expected):
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @p {sql_type} OUTPUT AS SET @p = {sql}")
    assert cursor.callproc("#p", (output(param_type),)) == (expected,)
    short = "y" if param_type is str else b"y"
    assert cursor.callproc("#p", (output(param_type, short),)) == (expected,)


@pytest.mark.parametrize("db_type, value", [
    (_mssql.SQLVARCHAR, "x"),
    (_mssql.SQLCHAR, "x"),
    (_mssql.SQLVARBINARY, b"x"),
    (_mssql.SQLBINARY, b"x"),
])
@pytest.mark.parametrize("max_length", [-1, 10])
def test_bind_value_longer_than_max_length(conn, db_type, value, max_length):
    sql_type = "varchar(max)" if isinstance(value, str) else "varbinary(max)"
    conn.cursor().execute(f"CREATE PROCEDURE #p @p {sql_type} OUTPUT AS RETURN DATALENGTH(@p)")
    for length in LENGTHS:
        if length > 8000 and conn._conn.tds_version < 7.2:
            continue
        proc = conn._conn.init_procedure("#p")
        proc.bind(value * length, db_type, output=True, max_length=max_length)
        assert proc.execute() == length
        assert proc.parameters[0] == value * length


def test_max_length_cuts_result(conn):
    conn.cursor().execute("CREATE PROCEDURE #p @p varchar(99) OUTPUT AS SET @p = 'abcdef'")
    proc = conn._conn.init_procedure("#p")
    proc.bind(None, _mssql.SQLVARCHAR, output=True, max_length=3)
    proc.execute()
    assert proc.parameters[0] == "abc"


def test_order_of_long_and_short_outputs(conn):
    """The server sends long values after the short ones."""
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @a nvarchar(max) OUTPUT, @b varbinary(max) OUTPUT, "
                   "@c int OUTPUT, @d nvarchar(max) OUTPUT AS SET @c = 7")
    # Before TDS 7.2 the server rejects the types that are needed for longer values.
    long = 5000 if conn._conn.tds_version < 7.2 else 9000
    for a, b, d in ((long, 10, 10), (10, long, 10), (10, 10, long), (long, long, long)):
        values = ("a" * a, b"b" * b, "d" * d)
        result = cursor.callproc("#p", (output(str, values[0]), output(bytes, values[1]),
                                        output(int), output(str, values[2])))
        assert result == (*values[:2], 7, values[2])


@pytest.mark.parametrize("result", ["value", "null"])
def test_order_of_bound_text_and_image_outputs(conn, result):
    """The server sends TEXT and IMAGE values last, also if they are short or NULL."""
    if conn._conn.tds_version < 7.2:
        pytest.skip("The server rejects TEXT and IMAGE output parameters before TDS 7.2")
    conn.cursor().execute(
        "CREATE PROCEDURE #p @a nvarchar(max) OUTPUT, @b varchar(9) OUTPUT, "
        "@c varbinary(max) OUTPUT, @d int OUTPUT AS SET @d = 7"
        + ("; SELECT @a = NULL, @c = NULL" if result == "null" else ""))
    proc = conn._conn.init_procedure("#p")
    proc.bind("a" * 300, _mssql.SQLTEXT, output=True)
    proc.bind("b", _mssql.SQLVARCHAR, output=True)
    proc.bind(b"c" * 300, _mssql.SQLIMAGE, output=True)
    proc.bind(None, _mssql.SQLINT4, output=True)
    proc.execute()
    text, image = (None, None) if result == "null" else ("a" * 300, b"c" * 300)
    assert [proc.parameters[i] for i in range(4)] == [text, "b", image, 7]


def test_long_result_is_null(conn):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @a nvarchar(max) OUTPUT, @b int OUTPUT, "
                   "@c nvarchar(max) OUTPUT AS SELECT @a = NULL, @b = 7")
    result = cursor.callproc("#p", (output(str, "a" * 5000), output(int), output(str, "c" * 5000)))
    assert result == (None, 7, "c" * 5000)


def test_long_non_ascii_bytes_as_text(conn):
    conn.cursor().execute("CREATE PROCEDURE #p @p nvarchar(max) OUTPUT AS SET @p = @p")
    proc = conn._conn.init_procedure("#p")
    value = "Ж" * 3000
    if conn._conn.tds_version < 7.2:
        with pytest.raises(_mssql.MSSQLDriverException, match="too long"):
            proc.bind(value.encode(), _mssql.SQLVARCHAR, output=True)
        return
    proc.bind(value.encode(), _mssql.SQLVARCHAR, output=True)
    proc.execute()
    assert proc.parameters[0] == value
