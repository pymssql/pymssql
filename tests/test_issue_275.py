"""callproc() does not truncate long input arguments.

Issue: https://github.com/pymssql/pymssql/issues/275
"""

import pytest

import pymssql

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    connection = pymssqlconn(autocommit=True)
    yield connection
    connection.close()


def _echo(conn, sql_type, value):
    """Return *value* after passing it to a parameter of type *sql_type*."""
    cursor = conn.cursor()
    cursor.execute(f"CREATE PROCEDURE #p @v {sql_type} AS SELECT @v")
    cursor.callproc("#p", (value,))
    return cursor.fetchone()[0]


# A parameter holds 8000 bytes: 4000 characters of NVARCHAR or 8000 of VARCHAR.
@pytest.mark.parametrize("char, length", [
    ("ж", 2000), ("ж", 2001), ("ж", 4000), ("ж", 4001), ("ж", 100000),
    ("😀", 2000), ("😀", 2001),
    ("a", 8000), ("a", 8001), ("a", 100000),
])
def test_callproc_long_string(conn, char, length):
    assert _echo(conn, "nvarchar(max)", char * length) == char * length


@pytest.mark.parametrize("length", [8000, 8001, 100000])
def test_callproc_long_bytes(conn, length):
    assert _echo(conn, "varbinary(max)", b"\xff" * length) == b"\xff" * length


@pytest.mark.parametrize("char, length", [("ж", 4000), ("a", 8000)])
def test_callproc_longest_sql_variant(conn, char, length):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @v sql_variant AS SELECT DATALENGTH(@v)")
    cursor.callproc("#p", (char * length,))
    assert cursor.fetchone()[0] == 8000


@pytest.mark.parametrize("value", ["ж" * 4001, "a" * 8001, b"a" * 8001],
                         ids=["ж", "a", "bytes"])
def test_callproc_too_long_for_sql_variant(conn, value):
    with pytest.raises(pymssql.Error, match="sql_variant"):
        _echo(conn, "sql_variant", value)


@pytest.mark.parametrize("sql_type, value", [
    ("nvarchar(max)", "a" * 9000),
    ("nvarchar(max)", "ж" * 4000),
    ("varbinary(max)", b"a" * 9000),
], ids=["a", "ж", "bytes"])
def test_callproc_long_value_tds71(sql_type, value):
    # Server-side parameters need TDS 7.2.
    with pymssqlconn(tds_version="7.1", server_side_params=False) as connection:
        assert _echo(connection, sql_type, value) == value


def test_callproc_long_xml_with_encoding(conn):
    """SQL Server rejects encoding="utf-8" in XML sent as Unicode."""
    text = "a" * 9000
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #p @v xml AS "
                   "SELECT @v.value('/a[1]', 'varchar(max)')")
    cursor.callproc("#p", (f'<?xml version="1.0" encoding="utf-8"?><a>{text}</a>',))
    assert cursor.fetchone()[0] == text
