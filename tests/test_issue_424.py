"""Placeholders inside literals, quoted names and comments are left alone.

Issue: https://github.com/pymssql/pymssql/issues/424
"""

import time

import pytest
from pymssql import _mssql

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    connection = pymssqlconn(autocommit=True)
    yield connection
    connection.close()


def test_like_pattern_with_parameter(conn):
    cursor = conn.cursor()
    cursor.execute("SELECT 'my summary' AS title WHERE 'my summary' LIKE '%summary%' "
                   "AND 1 < %s", (1500,))

    assert cursor.fetchall() == [("my summary",)]


def test_like_pattern_with_named_parameter(conn):
    cursor = conn.cursor()
    cursor.execute("SELECT 1 WHERE 'a(x)s' LIKE '%(x)s' AND 5 = %(x)s", {"x": 5})

    assert cursor.fetchall() == [(1,)]


@pytest.mark.parametrize("sql, expected", [
    ("SELECT 'it''s %s', %s", b"SELECT 'it''s %s', 1"),
    ('SELECT "a%s", %s', b'SELECT "a%s", 1'),
    ("SELECT [a%s]]%d], %s", b"SELECT [a%s]]%d], 1"),
    ("SELECT %s -- 100%done\n", b"SELECT 1 -- 100%done\n"),
    ("SELECT /* %s\n%d */ %s", b"SELECT /* %s\n%d */ 1"),
    ("SELECT %s", b"SELECT 1"),
    ("SELECT %d%%", b"SELECT 1%%"),
])
def test_positional_substitution(sql, expected):
    assert _mssql.substitute_params(sql, (1,)) == expected


@pytest.mark.parametrize("charset", ["utf-8", "cp932"])
@pytest.mark.parametrize("comment", [
    "/* a /* %s */ don't %s */",
    "/* /* /* %s */ */ [%s */",
    "/*/* %s */*/",
    "/*/ %s */",
    "/* -- /* */ %s\n */",
])
def test_nested_comment(comment, charset):
    """T-SQL allows comments inside comments."""
    result = _mssql.substitute_params(f"SELECT {comment} %s, 'x%s'", (1,), charset=charset)
    assert result == f"SELECT {comment} 1, 'x%s'".encode(charset)

    named = comment.replace("%s", "%(x)s")
    result = _mssql.substitute_params(f"SELECT {named} %(x)s", {"x": 1}, charset=charset)
    assert result == f"SELECT {named} 1".encode(charset)


def test_value_is_not_put_into_nested_comment():
    """The value would end the comment, and the rest of it would be executed."""
    with pytest.raises(ValueError, match="inside"):
        _mssql.substitute_params("/* a /* b */ %s */ SELECT 1", ("*/ SELECT 2 --",))


def test_nested_comment_on_server(conn):
    cursor = conn.cursor()
    cursor.execute("SELECT /* a /* %s */ don't */ %s", (5,))

    assert cursor.fetchall() == [(5,)]


def test_value_with_quotes_does_not_affect_later_placeholders():
    result = _mssql.substitute_params("SELECT %s, %s", ("it's -- %s", 2))

    assert result == b"SELECT N'it''s -- %s', 2"


def test_missing_parameter_is_reported():
    with pytest.raises(ValueError, match="more placeholders in sql than params"):
        _mssql.substitute_params("SELECT %s, %s", (1,))


@pytest.mark.parametrize("sql, params", [
    ("SELECT '%d'", (5,)),
    ("SELECT '%d', %s", (5, 6)),
    ("SELECT '%(x)s'", {"x": 5}),
])
def test_parameter_for_quoted_placeholder_is_reported(sql, params):
    """Such a query used to be substituted; failing is better than sending '%d'."""
    with pytest.raises(ValueError, match="inside"):
        _mssql.substitute_params(sql, params)


@pytest.mark.parametrize("sql, expected", [
    ("SELECT 1 -- 100%done", b"SELECT 1 -- 100%done"),
    ("SELECT '%d'", b"SELECT '%d'"),
    ("SELECT %s -- 100%done", b"SELECT NULL -- 100%done"),
])
def test_none_params_with_quoted_placeholder(sql, expected):
    """None is one NULL value, but it also means no parameters, as before #424."""
    assert _mssql.substitute_params(sql, None) == expected


@pytest.mark.parametrize("sql", [
    "SELECT %s, 'it %s", "SELECT %s, [a %s", "SELECT %s /* %s", "SELECT %s /* /* */ %s",
])
def test_unterminated_text_is_left_alone(sql):
    assert _mssql.substitute_params(sql, (1,)) == sql.replace("%s", "1", 1).encode()


def test_multibyte_charset():
    """The second byte of these characters in CP932 is a bracket."""
    sql = "SELECT %s AS ゼ, %s AS ゾ"

    result = _mssql.substitute_params(sql, (1, 2), charset="cp932")
    assert result == "SELECT 1 AS ゼ, 2 AS ゾ".encode("cp932")


@pytest.mark.parametrize("sql", [
    "SELECT %s, '" + "a" * 4_000_000 + "'",
    "SELECT %s " + "x [" * 20_000,
    "SELECT %s " + "/* " * 20_000,
    "SELECT %s " + "/* " * 20_000 + "*/ " * 20_000,
], ids=["long-literal", "brackets", "comments", "nested-comments"])
def test_long_query_is_fast(sql):
    started = time.monotonic()
    _mssql.substitute_params(sql, (1,))
    assert time.monotonic() - started < 1
