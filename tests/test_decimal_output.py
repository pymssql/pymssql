"""Decimal output parameters work without a starting value."""

from decimal import Decimal

import pymssql
import pytest
from pymssql import _mssql

from .helpers import mssqlconn, pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def cursor():
    with pymssqlconn(autocommit=True) as connection:
        yield connection.cursor()


@pytest.mark.parametrize("sql_type, value", [
    ("decimal(18,4)", "12345678901234.5678"),
    ("numeric(10,2)", "-1.50"),
    ("decimal(38,38)", "0.12345678901234567890123456789012345678"),
    ("decimal(38,0)", "9" * 38),
])
def test_result_is_exact(cursor, sql_type, value):
    cursor.execute(f"CREATE PROCEDURE #p @out {sql_type} OUTPUT AS SET @out = {value}")

    result, = cursor.callproc("#p", (pymssql.output(Decimal),))

    assert isinstance(result, Decimal)
    assert str(result) == value


def test_procedure_gets_and_returns_null(cursor):
    cursor.execute("CREATE PROCEDURE #p @out decimal(9,2) OUTPUT, @was_null int OUTPUT AS "
                   "SET @was_null = IIF(@out IS NULL, 1, 0)")

    result = cursor.callproc("#p", (pymssql.output(Decimal), pymssql.output(int)))

    assert result == (None, 1)


def test_procedure_that_returns_rows(cursor):
    cursor.execute("CREATE PROCEDURE #p @out decimal(9,2) OUTPUT AS "
                   "SELECT 1; SET @out = 1.25")

    cursor.callproc("#p", (pymssql.output(Decimal),))
    assert cursor.fetchall() == [(1,)]
    assert cursor.nextset() is None

    assert cursor.proc_params == (Decimal("1.25"),)


@pytest.mark.parametrize("sql_type, value, rounded", [
    ("money", "1234567.8951", "1234567.90"),
    ("float", "1234567.891", "1234570"),
])
def test_other_types_need_a_value_with_decimals(cursor, sql_type, value, rounded):
    cursor.execute(f"CREATE PROCEDURE #p @out {sql_type} OUTPUT AS SET @out = {value}")

    assert cursor.callproc("#p", (pymssql.output(Decimal),)) == (Decimal(rounded),)

    parameter = pymssql.output(Decimal, Decimal("0.0000"))
    assert cursor.callproc("#p", (parameter,)) == (Decimal(value),)


@pytest.mark.parametrize("text", ["", " ", "abc", "NaN", "Infinity", "1_0"])
def test_result_that_is_not_a_number(cursor, text):
    cursor.execute("CREATE PROCEDURE #p @in int, @out varchar(9) OUTPUT AS "
                   f"SET @out = '{text}'")

    with pytest.raises(pymssql.InterfaceError, match=f"parameter 2 is not a number: '{text}'"):
        cursor.callproc("#p", (1, pymssql.output(Decimal)))


@pytest.mark.parametrize("returns_rows", [False, True])
def test_cursor_keeps_other_results_if_one_is_not_a_number(cursor, returns_rows):
    cursor.execute("CREATE PROCEDURE #p @bad varchar(9) OUTPUT, @good decimal(9,2) OUTPUT AS "
                   + ("SELECT 1; " if returns_rows else "")
                   + "SELECT @bad = 'abc', @good = 1.25; RETURN 7")
    parameters = (pymssql.output(Decimal), pymssql.output(Decimal))
    cursor.execute("SELECT 1 AS previous")
    cursor.fetchall()

    if returns_rows:
        cursor.callproc("#p", parameters)
        assert cursor.fetchall() == [(1,)]
    with pytest.raises(pymssql.InterfaceError, match="parameter 1 is not a number: 'abc'"):
        if returns_rows:
            cursor.nextset()
        else:
            cursor.callproc("#p", parameters)

    assert cursor.proc_params == (None, Decimal("1.25"))
    assert cursor.returnvalue == 7
    if not returns_rows:
        assert cursor.description is None


def test_call_that_was_not_sent_has_no_results(cursor):
    cursor.execute("CREATE PROCEDURE #p @out decimal(9,2) OUTPUT AS SET @out = 1.25")

    def parameters():
        yield pymssql.output(Decimal)
        cursor.connection.cursor().callproc("#p", (pymssql.output(Decimal),))

    with pytest.raises(pymssql.InterfaceError, match="Another stored procedure call"):
        cursor.callproc("#p", parameters())

    assert cursor.proc_params is None
    assert cursor.returnvalue is None


@pytest.fixture
def connection():
    with mssqlconn() as connection:
        yield connection


@pytest.mark.parametrize("dbtype", [_mssql.SQLDECIMAL, _mssql.SQLNUMERIC])
@pytest.mark.parametrize("value, null", [(None, False), (Decimal("5"), True)])
def test_named_parameter(connection, dbtype, value, null):
    connection.execute_non_query(
        "CREATE PROCEDURE #p @in int, @out decimal(9,2) OUTPUT, @was_null int OUTPUT AS "
        "SELECT @was_null = IIF(@out IS NULL, 1, 0), @out = @in + 0.25")

    proc = connection.init_procedure("#p")
    proc.bind(1, _mssql.SQLINT4, "@in")
    proc.bind(value, dbtype, "@out", output=True, null=null)
    proc.bind(None, _mssql.SQLINT4, "@was_null", output=True)
    proc.execute()

    assert proc.parameters["@out"] == Decimal("1.25")
    assert proc.parameters["@was_null"] == 1


def test_null_parameter_of_a_float_procedure_has_6_digits(connection):
    connection.execute_non_query(
        "CREATE PROCEDURE #p @out float OUTPUT AS SET @out = 1234567.891")

    proc = connection.init_procedure("#p")
    proc.bind(Decimal("5"), _mssql.SQLDECIMAL, "@out", output=True, null=True)
    proc.execute()
    assert proc.parameters["@out"] == Decimal("1234570")

    proc = connection.init_procedure("#p")
    proc.bind(None, _mssql.SQLFLT8, "@out", output=True)
    proc.execute()
    assert proc.parameters["@out"] == 1234567.891


def test_other_results_are_stored_if_one_is_not_a_number(connection):
    connection.execute_non_query(
        "CREATE PROCEDURE #p @bad varchar(9) OUTPUT, @good decimal(9,2) OUTPUT AS "
        "SELECT @bad = 'abc', @good = 1.25")

    proc = connection.init_procedure("#p")
    proc.bind(None, _mssql.SQLDECIMAL, "@bad", output=True)
    proc.bind(None, _mssql.SQLDECIMAL, "@good", output=True)
    with pytest.raises(_mssql.MSSQLDriverException, match="@bad is not a number"):
        proc.execute()

    assert proc.parameters["@bad"] is None
    assert proc.parameters["@good"] == Decimal("1.25")
    assert connection.execute_scalar("SELECT 1") == 1


@pytest.mark.parametrize("precision", [1, 2, 9, 10, 17, 18, 19, 20, 28, 29, 38])
def test_fetched_decimal_is_exact(cursor, precision):
    """Decimals of up to 19 digits fit in 64 bits, longer ones take up to 128 bits."""
    for scale in {0, 1, precision // 2, precision - 1, precision}:
        digits = "9" * (precision - scale) or "0"
        largest = f"{digits}.{'9' * scale}" if scale else digits
        smallest = f"0.{'0' * (scale - 1)}1" if scale else "1"
        zero = f"0.{'0' * scale}" if scale else "0"
        values = [largest, "-" + largest, smallest, "-" + smallest, zero]
        columns = ", ".join(f"CAST('{value}' AS decimal({precision},{scale}))" for value in values)
        cursor.execute(f"SELECT {columns}")

        assert [str(value) for value in cursor.fetchone()] == [str(Decimal(v)) for v in values]


@pytest.mark.parametrize("scale", [0, 10])
@pytest.mark.parametrize("value", [
    10**18, 10**19, 10**27, 10**27 + 1, 10**36, 10**37, 2**64 - 1, 2**64, 2**96 - 1, 2**96])
def test_fetched_decimal_with_zeros_inside(cursor, value, scale):
    """No digits are lost if a part of the number is zero."""
    text = str(value)
    if scale:
        text = f"{text[:-scale]}.{text[-scale:]}"
    cursor.execute(f"SELECT CAST('{text}' AS decimal(38,{scale})), "
                   f"CAST('-{text}' AS decimal(38,{scale}))")
    assert [str(number) for number in cursor.fetchone()] == [text, "-" + text]


def test_fetched_decimals_of_many_rows(cursor):
    """Each row has its own sign, digits and NULLs."""
    cursor.execute("SELECT NULLIF(CAST(n - 3 AS decimal(9,2)), 0), CAST(n * 1.5 AS decimal(30,3)) "
                   "FROM (VALUES (1), (2), (3), (4)) v(n) ORDER BY n")

    assert cursor.fetchall() == [
        (Decimal(-2), Decimal("1.5")), (Decimal(-1), Decimal(3)),
        (None, Decimal("4.5")), (Decimal(1), Decimal(6))]
