"""Bytes parameters: the literal form depends on the content, the value does not.

Issue: https://github.com/pymssql/pymssql/issues/276
"""

import pytest

from pymssql._mssql import substitute_params

from .helpers import pymssqlconn

UTF16 = "Фрязино".encode("utf-16-le")
UTF16_SPACE = "Фрязино ".encode("utf-16-le")

# Bytes below 0x80 without a NUL are sent as a varchar literal, others as hex.
VALUES = [
    pytest.param(UTF16, b"'" + UTF16 + b"'", id="ascii-range"),
    pytest.param(UTF16_SPACE, b"0x" + UTF16_SPACE.hex().encode(), id="with-nul"),
    pytest.param(b"it's", b"'it''s'", id="quote"),
    pytest.param(b"\x01\x02", b"'\x01\x02'", id="control"),
    pytest.param(b"\x00\x01", b"0x0001", id="nul"),
    pytest.param(b"\xff\xfe", b"0xfffe", id="high"),
]


@pytest.fixture
def conn():
    with pymssqlconn() as connection:
        yield connection


@pytest.mark.parametrize("value, literal", VALUES)
def test_bytes_literal_form(value, literal):
    assert substitute_params(b"%s", (value,)) == literal


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("value, literal", VALUES)
def test_bytes_value_is_preserved(conn, value, literal):
    cursor = conn.cursor()
    cursor.execute("SELECT CONVERT(varbinary(100), %s)", (value,))

    assert cursor.fetchone()[0] == value


@pytest.mark.mssql_server_required
def test_ascii_bytes_are_sent_as_varchar(conn):
    """ASCII bytes stay varchar, so they can use an index on a varchar column (#624)."""
    cursor = conn.cursor()
    cursor.execute("SELECT CONVERT(varchar(30), SQL_VARIANT_PROPERTY(%s, "
                   "'BaseType'))", (b"abc",))
    assert cursor.fetchone()[0] == "varchar"

    cursor.execute("SELECT CONVERT(varchar(30), SQL_VARIANT_PROPERTY(%s, "
                   "'BaseType'))", ("abc",))
    assert cursor.fetchone()[0] == "nvarchar"
