"""Decimals sent by bulk_copy() and callproc() are stored exactly, or raise an error."""

from decimal import Decimal

import pytest

import pymssql
from pymssql import _mssql

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

# Each value and a type that holds it exactly.
EXACT = [
    ("1E+3", "decimal(38,10)"),
    ("-1.5E+3", "decimal(38,10)"),
    ("1E-7", "decimal(38,10)"),
    ("-1E-7", "decimal(38,10)"),
    ("0E+3", "decimal(38,10)"),
    ("0E+50", "decimal(38,10)"),
    ("0E-10", "decimal(38,10)"),
    ("1E+37", "decimal(38,0)"),
    ("1E-38", "decimal(38,38)"),
    ("-0.00", "decimal(38,10)"),
    ("123.450", "decimal(38,10)"),
    ("9" * 34, "decimal(38,0)"),
    ("-" + "9" * 38, "decimal(38,0)"),
    ("0." + "9" * 38, "decimal(38,38)"),
    ("9" * 28 + "." + "9" * 10, "decimal(38,10)"),
]
# Values that no decimal type of SQL Server holds.
IMPOSSIBLE = [
    "NaN", "sNaN", "Infinity", "-Infinity", "1E+38", "1E-39", "9" * 39, "1." + "1" * 38,
    "1E+999999999", "1E-999999999",
]


@pytest.fixture
def conn():
    connection = pymssqlconn()
    yield connection
    connection.close()


@pytest.mark.parametrize("text, column_type", EXACT)
def test_bulk_copy_exact_decimal(conn, text, column_type):
    cursor = conn.cursor()
    cursor.execute(f"CREATE TABLE #d (value {column_type})")
    conn.bulk_copy("#d", [(Decimal(text),)] * 3)
    cursor.execute("SELECT value FROM #d")
    assert cursor.fetchall() == [(Decimal(text),)] * 3


@pytest.mark.parametrize("column_type", ["int", "bigint", "money", "float", "decimal(5,0)"])
def test_bulk_copy_decimal_exponent_to_other_types(conn, column_type):
    cursor = conn.cursor()
    cursor.execute(f"CREATE TABLE #d (value {column_type})")
    conn.bulk_copy("#d", [(Decimal("1E+3"),)])
    cursor.execute("SELECT value FROM #d")
    assert cursor.fetchall() == [(1000,)]


@pytest.mark.parametrize("text", IMPOSSIBLE)
def test_bulk_copy_impossible_decimal(conn, text):
    conn.cursor().execute("CREATE TABLE #d (value decimal(38,10))")
    with pytest.raises(_mssql.MSSQLDriverException, match="38 digits"):
        conn.bulk_copy("#d", [(Decimal(text),)])


@pytest.mark.parametrize("text, column_type", EXACT)
def test_callproc_exact_decimal(conn, text, column_type):
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @value {column_type} AS SELECT @value")
    cursor.callproc("#p", (Decimal(text),))
    assert cursor.fetchall() == [(Decimal(text),)]


@pytest.mark.parametrize("text", IMPOSSIBLE)
def test_callproc_impossible_decimal(conn, text):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @value decimal(38,10) AS SELECT @value")
    with pytest.raises(pymssql.InterfaceError, match="38 digits"):
        cursor.callproc("#p", (Decimal(text),))
    cursor.callproc("#p", (Decimal(5),))
    assert cursor.fetchall() == [(5,)]


def test_bind_subclass_by_its_value(conn):
    class Price(Decimal):
        def __str__(self):
            return "7"

        def __format__(self, spec):
            return "7"

    conn.cursor().execute("CREATE PROCEDURE #p @value decimal(38,10) AS SELECT @value")
    proc = conn._conn.init_procedure("#p")
    proc.bind(Price("1.25"), _mssql.SQLDECIMAL, "@value")
    proc.execute()
    assert [row[0] for row in conn._conn] == [Decimal("1.25")]
