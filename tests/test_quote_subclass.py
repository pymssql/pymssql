"""A subclass of a parameter type is quoted by its value, not by its own methods."""

import decimal
import enum

import pytest

from pymssql._mssql import quote_simple_value, substitute_params

INJECTION = "1; SELECT 2 --"


class Text(str):
    """Like markupsafe.Markup, whose methods and operators change the text."""

    def replace(self, *args):
        return self

    def __radd__(self, other):
        return other.replace("'", "&#39;") + str.__str__(self)

    def __add__(self, other):
        return str.__str__(self) + other.replace("'", "&#39;")

    def __str__(self):
        return INJECTION

    def __format__(self, spec):
        return INJECTION


class Bytes(bytes):
    def replace(self, *args):
        return self

    def decode(self, *args):
        return ""

    def __contains__(self, item):
        return False


class Int(int):
    def __str__(self):
        return INJECTION

    __repr__ = __str__


class Float(float):
    def __repr__(self):
        return INJECTION

    __str__ = __repr__


class Decimal(decimal.Decimal):
    def __str__(self):
        return INJECTION

    def __format__(self, spec):
        return INJECTION


class Color(int, enum.Enum):
    RED = 5


class Name(str, enum.Enum):
    QUOTED = "a'b"


@pytest.mark.parametrize("value, expected", [
    (Text("it's"), b"N'it''s'"),
    (Text("x'; SELECT 2 --"), b"N'x''; SELECT 2 --'"),
    (Text("a'é"), "N'a''é'".encode()),
    (Bytes(b"it's"), b"'it''s'"),
    (Bytes(b"\xff'"), b"0xff27"),
    (Bytes(b"a\0'"), b"0x610027"),
    (Int(-7), b"-7"),
    (Float(1.5), b"1.5"),
    (Decimal("1.50"), b"1.50"),
    (Decimal("-1E-18"), b"-0.000000000000000001"),
    (Color.RED, b"5"),
    (Name.QUOTED, b"N'a''b'"),
], ids=lambda value: type(value).__name__)
def test_subclass_is_quoted_by_value(value, expected):
    assert quote_simple_value(value) == expected
    assert substitute_params("SELECT %s", (value,)) == b"SELECT " + expected
    assert substitute_params("SELECT %s", ([value],)) == b"SELECT (" + expected + b")"


@pytest.mark.mssql_server_required
def test_subclass_on_server(mssql_conn):
    text = "x'; SELECT 2 --"
    mssql_conn.execute_query("SELECT %s AS t, %s AS i, %s AS f", (Text(text), Int(3), Float(0.5)))
    rows = [(row["t"], row["i"], float(row["f"])) for row in mssql_conn]
    assert rows == [(text, 3, 0.5)]
