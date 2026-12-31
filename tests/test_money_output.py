"""MONEY and SMALLMONEY values are exact."""

from decimal import Decimal

import pytest
from pymssql import output

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

SMALL = ["214748.3647", "-214748.3648", "0.0000", "0.0001", "-0.0001", "1.5000", "-1.0000"]
LARGE = SMALL + ["922337203685477.5807", "-922337203685477.5808", "429496.7296",
                 "-429496.7296", "429496.7295"]


@pytest.fixture
def cursor():
    with pymssqlconn(autocommit=True) as connection:
        yield connection.cursor()


@pytest.mark.parametrize("sql_type, values", [("smallmoney", SMALL), ("money", LARGE)])
def test_fetched_value(cursor, sql_type, values):
    cursor.execute("SELECT " + ", ".join(f"CAST('{v}' AS {sql_type})" for v in values))
    assert [str(value) for value in cursor.fetchone()] == values


@pytest.mark.parametrize("sql_type, values", [("smallmoney", SMALL), ("money", LARGE)])
def test_output_value(cursor, sql_type, values):
    cursor.execute(f"CREATE PROCEDURE #p @p {sql_type} OUTPUT AS SET @p = @p")
    for value in values:
        assert cursor.callproc("#p", (output(Decimal, Decimal(value)),)) == (Decimal(value),)
