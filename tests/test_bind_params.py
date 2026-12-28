"""Unit tests of the statement and values that server-side parameters send."""

import datetime
import decimal
import struct
import uuid
from decimal import Decimal

import pytest
from pymssql import _mssql

# Type codes of DB-Library and, for NVARCHAR, of the TDS protocol.
INT4, FLT8 = _mssql.SQLINT4, _mssql.SQLFLT8
VARCHAR, TEXT = _mssql.SQLVARCHAR, _mssql.SQLTEXT
VARBINARY, IMAGE = _mssql.SQLVARBINARY, _mssql.SQLIMAGE
NVARCHAR, NTEXT = 231, 99


def bind(query, params, charset="utf-8", use_datetime2=False):
    return _mssql.bind_params(query, params, use_datetime2, charset)


def statement(query, params, charset="utf-8"):
    return bind(query, params, charset)[0]


@pytest.mark.parametrize("query, params, expected, used", [
    ("SELECT %s", (1,), b"SELECT  @__p1 ", 1),
    ("SELECT %d", 1, b"SELECT  @__p1 ", 1),
    # A parameter does not join the words next to it.
    ("SELECT%s", (1,), b"SELECT @__p1 ", 1),
    ("WHERE a=%sAND b=%s", (1, 2), b"WHERE a= @__p1 AND b= @__p2 ", 2),
    ("SELECT x-%s", (-1,), b"SELECT x- @__p1 ", 1),
    ("SELECT %(a)s, %(b)s", {"b": 1, "a": 2}, b"SELECT  @__p1 ,  @__p2 ", 2),
    ("SELECT %(a)s, %(a)s", {"a": 1}, b"SELECT  @__p1 ,  @__p1 ", 2),
    ("SELECT %(b)s", {"a": object(), "b": 1}, b"SELECT  @__p1 ", 1),
    ("a IN %s", ((1, None, "x"),), b"a IN  ( @__p1 , NULL , @__p2 ) ", 1),
    ("a IN %(a)s OR b IN %(a)s", {"a": [1, 2]},
     b"a IN  ( @__p1 , @__p2 )  OR b IN  ( @__p1 , @__p2 ) ", 2),
    ("a IN %s", ((),), b"a IN  () ", 1),
])
def test_statement(query, params, expected, used):
    result = bind(query, params)
    assert result[0] == expected
    assert result[3] == used


def test_every_parameter_is_declared_and_has_a_value():
    _, declarations, values, _ = bind("SELECT %s, %s, %s", (1, None, "x"))
    assert [d.split()[0] for d in declarations] == [b"@__p1", b"@__p2"]
    assert len(values) == 2


@pytest.mark.parametrize("value, constant", [
    (None, b"NULL"), ("", b"N''"), (b"", b"''"), (bytearray(), b"0x"),
])
def test_constants_stay_in_the_text(value, constant):
    assert bind("SELECT %s", (value,)) == (b"SELECT  " + constant + b" ", [], [], 1)


@pytest.mark.parametrize("query, expected", [
    ("SELECT '%s' + %s", b"SELECT '%s' +  @__p1 "),
    ("SELECT [a%s], %s", b"SELECT [a%s],  @__p1 "),
    ('SELECT "a%s", %s', b'SELECT "a%s",  @__p1 '),
    ("SELECT %s -- %s", b"SELECT  @__p1  -- %s"),
    ("SELECT /* a /* %s */ %s */ %s", b"SELECT /* a /* %s */ %s */  @__p1 "),
])
def test_protected_text_is_left_alone(query, expected):
    assert statement(query, ("x",)) == expected


def test_query_without_placeholders():
    assert bind("SELECT 1", None) == (b"SELECT 1", [], [], 0)
    assert bind("SELECT '%s'", ()) == (b"SELECT '%s'", [], [], 0)


def test_multibyte_charset():
    """The second byte of this character is '[' in CP932."""
    character = b"\x83[".decode("cp932")
    query = f"SELECT N'{character}', %s"
    assert statement(query, (1,), "cp932") == b"SELECT N'\x83[',  @__p1 "


def test_bytes_query():
    assert statement(b"SELECT %s", (1,)) == b"SELECT  @__p1 "


@pytest.mark.parametrize("query, params", [
    ("SELECT %s, %s", (1,)),
    ("SELECT %s", ()),
    ("SELECT %(a)s", {"b": 1}),
    ("SELECT '%s'", (1,)),
    ("SELECT '%(a)s'", {"a": 1}),
])
def test_errors_are_those_of_substitute_params(query, params):
    with pytest.raises(ValueError) as expected:
        _mssql.substitute_params(query, params)
    with pytest.raises(ValueError) as actual:
        bind(query, params)
    assert str(actual.value) == str(expected.value)


def test_number_of_the_first_parameter():
    assert _mssql.bind_params("SELECT %s", (1,), first=5)[:2] == (
        b"SELECT  @__p5 ", [b"@__p5 int"])


def bind_value(value, **kwargs):
    """Return the SQL type, wire type and data of a single value."""
    text, (declaration,), ((wire_type, data),), used = bind("SELECT %s", (value,), **kwargs)
    assert text == b"SELECT  @__p1 "
    assert used == 1
    name, sql_type = declaration.decode("ascii").split(" ", 1)
    assert name == "@__p1"
    return sql_type, wire_type, data


@pytest.mark.parametrize("value", [True, False, 0, 1, -1, 2**31 - 1, -2**31])
def test_int(value):
    sql_type, wire_type, data = bind_value(value)
    assert (sql_type, wire_type) == ("int", INT4)
    assert struct.unpack("=i", data) == (value,)


@pytest.mark.parametrize("value, sql_type", [
    (2**31, "decimal(10,0)"),
    (-2**31 - 1, "decimal(10,0)"),
    (2**63, "decimal(19,0)"),
    (10**38 - 1, "decimal(38,0)"),
    (10**38, "decimal(38,0)"),  # the server reports the overflow
])
def test_large_int(value, sql_type):
    assert bind_value(value) == (sql_type, NVARCHAR, str(value).encode())


@pytest.mark.parametrize("value", [0.0, 1.5, -0.1, 1e300, 5e-324])
def test_float(value):
    sql_type, wire_type, data = bind_value(value)
    assert (sql_type, wire_type) == ("float", FLT8)
    assert struct.unpack("=d", data) == (value,)


@pytest.mark.parametrize("value, sql_type, text", [
    ("0", "decimal(1,0)", "0"),
    ("1", "decimal(1,0)", "1"),
    ("1.50", "decimal(3,2)", "1.50"),
    ("-0.10", "decimal(2,2)", "-0.10"),
    ("1E+5", "decimal(6,0)", "100000"),
    ("1E-18", "decimal(18,18)", "0.000000000000000001"),
    ("9" * 38, "decimal(38,0)", "9" * 38),
    ("0." + "1" * 38, "decimal(38,38)", "0." + "1" * 38),
    # Leading zeros do not count.
    ("0" * 5 + "1" * 38, "decimal(38,0)", "1" * 38),
])
def test_decimal(value, sql_type, text):
    assert bind_value(Decimal(value)) == (sql_type, NVARCHAR, text.encode())


@pytest.mark.parametrize("value, digits", [
    (Decimal(0.1), 55),  # the server would round it
    (Decimal(1.1), 52),
    (Decimal("0." + "1" * 39), 39),
    (Decimal("1." + "1" * 38), 39),
    (Decimal("-1." + "0" * 38), 39),
    (Decimal("9" * 39), 39),
])
def test_decimal_with_too_many_digits(value, digits):
    with pytest.raises(ValueError, match=f"Decimal has {digits} digits.* 38"):
        bind_value(value)


@pytest.mark.parametrize("value", ["1E+50", "-1.5E+100", "1E-50"])
def test_decimal_that_only_a_float_can_hold(value):
    sql_type, wire_type, data = bind_value(Decimal(value))
    assert (sql_type, wire_type) == ("float", FLT8)
    assert struct.unpack("=d", data) == (float(value),)


@pytest.mark.parametrize("value", [
    float("nan"), float("inf"), float("-inf"),
    Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("1E+400"),
])
def test_number_the_server_cannot_hold(value):
    with pytest.raises(ValueError, match=type(value).__name__):
        bind_value(value)


@pytest.mark.parametrize("character, units", [("a", 1), ("\u4e2d", 1), ("\U0001f600", 2)])
def test_str(character, units):
    longest = character * (4000 // units)
    assert bind_value(longest) == ("nvarchar(4000)", NVARCHAR, longest.encode("utf-8"))
    longer = longest + "a"
    assert bind_value(longer) == ("nvarchar(max)", NTEXT, longer.encode("utf-8"))


@pytest.mark.parametrize("value", ["a\0b", "\0", "it's", "a\\\nb", "--", "/*"])
def test_str_is_sent_unchanged(value):
    assert bind_value(value)[2].decode("utf-8") == value


def test_str_in_the_client_charset():
    assert bind_value("\xe9", charset="cp1252")[2] == b"\xe9"
    with pytest.raises(UnicodeEncodeError):
        bind_value("\u4e2d", charset="cp1252")


def test_uuid():
    value = uuid.uuid4()
    assert bind_value(value) == ("nvarchar(36)", NVARCHAR, str(value).encode())


@pytest.mark.parametrize("value, sql_type, wire_type", [
    (b"a" * 8000, "varchar(8000)", VARCHAR),
    (b"a" * 8001, "varchar(max)", TEXT),
    (b"\xff" * 8000, "varbinary(8000)", VARBINARY),
    (b"\xff" * 8001, "varbinary(max)", IMAGE),
    (b"a\0", "varbinary(8000)", VARBINARY),
    (bytearray(b"a" * 8000), "varbinary(8000)", VARBINARY),
    (bytearray(b"a" * 8001), "varbinary(max)", IMAGE),
])
def test_bytes(value, sql_type, wire_type):
    assert bind_value(value) == (sql_type, wire_type, bytes(value))


ZONE = datetime.timezone(datetime.timedelta(hours=-5, minutes=-30))


@pytest.mark.parametrize("value, use_datetime2, text", [
    (datetime.datetime(2026, 1, 2, 3, 4, 5, 678901), False, "2026-01-02 03:04:05.678"),
    (datetime.datetime(2026, 1, 2, 3, 4, 5, 678901), True, "2026-01-02 03:04:05.678901"),
    (_mssql.datetime2(2026, 1, 2, 3, 4, 5, 678901), False, "2026-01-02 03:04:05.678901"),
    (datetime.datetime(2026, 1, 2, 3, 4, 5, 6, ZONE), False,
     "2026-01-02 03:04:05.000006-05:30"),
    (datetime.datetime(1, 1, 1), False, "0001-01-01 00:00:00.000"),
    (datetime.date(2026, 1, 2), False, "2026-01-02"),
    (datetime.time(3, 4, 5, 6), False, "03:04:05.000006"),
])
def test_date_and_time(value, use_datetime2, text):
    assert bind_value(value, use_datetime2=use_datetime2) == (
        "varchar(40)", VARCHAR, text.encode())
    # The text is that of the literal.
    assert _mssql.quote_simple_value(value, use_datetime2) == f"'{text}'".encode()


@pytest.mark.parametrize("value", [object(), {1}, 1j, [1]])
def test_unsupported_type(value):
    with pytest.raises(ValueError, match="Unsupported parameter type"):
        bind("SELECT %s", ([value],))


def _evil(base, *args):
    """Return an instance of a subclass of base that lies about its value."""
    def lie(self, *args, **kwargs):
        return "evil"

    names = ("__str__", "__repr__", "__format__", "__len__", "__index__", "__int__",
             "__float__", "encode", "replace", "decode", "isascii", "as_tuple")
    return type("Evil", (base,), {name: lie for name in names})(*args)


@pytest.mark.parametrize("base, args, expected", [
    (str, ("text",), "text"),
    (int, (5,), 5),
    (int, (2**40,), 2**40),
    (float, (1.5,), 1.5),
    (Decimal, ("1.50",), Decimal("1.50")),
    (bytes, (b"text",), b"text"),
])
def test_subclass_is_sent_by_its_value(base, args, expected):
    assert bind_value(_evil(base, *args)) == bind_value(expected)


@pytest.mark.parametrize("base, constant", [(str, b"N''"), (bytes, b"''")])
def test_empty_subclass_is_a_constant(base, constant):
    assert statement("SELECT %s", (_evil(base),)) == b"SELECT  " + constant + b" "


def test_decimal_context_does_not_matter():
    with decimal.localcontext() as context:
        context.prec = 3
        assert bind_value(Decimal("1234.5678"))[2] == b"1234.5678"
