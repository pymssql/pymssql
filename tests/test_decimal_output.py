"""Decimal output parameters work without a starting value."""

from decimal import Decimal

import pymssql
import pytest

from .helpers import pymssqlconn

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


def test_result_that_is_not_a_number(cursor):
    cursor.execute("CREATE PROCEDURE #p @out varchar(9) OUTPUT AS SET @out = 'abc'")

    with pytest.raises(pymssql.InterfaceError, match="not a number: 'abc'"):
        cursor.callproc("#p", (pymssql.output(Decimal),))
