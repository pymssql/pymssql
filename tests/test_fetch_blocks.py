"""Tests for fetchall() and fetchmany(), which read rows from DB-Library in blocks."""

import datetime
import decimal
import gc
import uuid

import pytest

import pymssql

from .helpers import pymssqlconn, rss_kib

pytestmark = pytest.mark.mssql_server_required

BLOCK_ROWS = 256  # As in _mssql.pyx.
MAX_COPIED_VALUE = 16384  # As in _mssql.pyx.
AROUND_BLOCKS = [0, 1, BLOCK_ROWS - 1, BLOCK_ROWS, BLOCK_ROWS + 1, 2 * BLOCK_ROWS,
                 2 * BLOCK_ROWS + 1]


@pytest.fixture
def cursor():
    with pymssqlconn(autocommit=True) as conn:
        cursor = conn.cursor()
        create_numbers(cursor)
        yield cursor


def create_numbers(cursor):
    # The primary key lets the server send rows before it has computed all of them, so
    # that an error arrives after rows.
    cursor.execute("CREATE TABLE #numbers (n int PRIMARY KEY)")
    cursor.execute("INSERT INTO #numbers SELECT TOP 1000 ROW_NUMBER() OVER "
                   "(ORDER BY (SELECT 1)) FROM sys.all_columns")


def numbers(count, columns='n'):
    """Return a query for the numbers n from 1 to count. The columns can use n."""
    return f"SELECT {columns} FROM #numbers WHERE n <= {count} ORDER BY n OPTION (MAXDOP 1)"


@pytest.mark.parametrize('count', AROUND_BLOCKS)
def test_fetchall_returns_all_rows(cursor, count):
    cursor.execute(numbers(count))
    assert cursor.fetchall() == [(n,) for n in range(1, count + 1)]
    assert cursor.rowcount == count
    assert cursor.rownumber == count
    assert cursor.fetchall() == []


@pytest.mark.parametrize('size', [size for size in AROUND_BLOCKS if size > 0])
def test_fetchmany_returns_size_rows(cursor, size):
    count = 600
    cursor.execute(numbers(count))
    rows = []
    while True:
        part = cursor.fetchmany(size)
        assert len(part) == min(size, count - len(rows))
        if not part:
            break
        rows += part
    assert rows == [(n,) for n in range(1, count + 1)]
    assert cursor.rownumber == count


def test_fetchmany_does_not_read_ahead(cursor):
    cursor.execute(numbers(1000) + "; SELECT 'second'")
    assert cursor.fetchmany(3) == [(1,), (2,), (3,)]
    assert cursor.fetchone() == (4,)
    assert cursor.fetchmany(BLOCK_ROWS)[-1] == (4 + BLOCK_ROWS,)
    assert next(cursor) == (5 + BLOCK_ROWS,)
    assert cursor.fetchall()[-1] == (1000,)
    assert cursor.nextset()
    assert cursor.fetchall() == [('second',)]


def test_nextset_after_a_part_of_the_rows(cursor):
    cursor.execute(numbers(1000) + "; SELECT 'second'")
    cursor.fetchmany(10)
    assert cursor.nextset()
    assert cursor.fetchmany(10) == [('second',)]
    assert not cursor.nextset()


def test_fetchmany_of_no_rows(cursor):
    cursor.execute('SELECT 1')
    assert cursor.fetchmany(0) == []
    assert cursor.fetchmany(1) == [(1,)]


def test_values_are_the_same_as_from_fetchone(cursor):
    query = """
        SELECT CAST(1 AS bit), CAST(255 AS tinyint), CAST(-32768 AS smallint), -5,
               CAST(9223372036854775807 AS bigint), CAST(0.1 AS float), CAST(-1.5 AS real),
               CAST(-922337203685477.5808 AS money),
               CAST(1234567890.123456789012345678901234567 AS decimal(38, 27)),
               CAST('0001-01-01' AS date), CAST('23:59:59.123456' AS time),
               CAST('9999-12-31 23:59:59.999999' AS datetime2),
               CAST('2024-02-29 12:00' AS datetime),
               CAST('2024-01-01 01:02:03 +05:30' AS datetimeoffset),
               N'\u00e9\u65e5', '', 0x00ff, CAST(0x AS varbinary(5)), NULL,
               CAST('6F9619FF-8B86-D011-B42D-00C04FC964FF' AS uniqueidentifier)"""
    cursor.execute(query)
    expected = cursor.fetchone()
    assert expected[7:10] == (
        decimal.Decimal('-922337203685477.5808'),
        decimal.Decimal('1234567890.123456789012345678901234567'),
        datetime.date(1, 1, 1))
    for fetch in (cursor.fetchall, lambda: cursor.fetchmany(5)):
        cursor.execute(query)
        rows = fetch()
        assert rows == [expected]
        assert [type(value) for value in rows[0]] == [type(value) for value in expected]


def test_decimal_does_not_use_the_context(cursor):
    with decimal.localcontext() as context:
        context.prec = 2
        cursor.execute("SELECT CAST(123456.789 AS decimal(18, 3)), CAST(1234.5678 AS money)")
        assert cursor.fetchall() == [(decimal.Decimal('123456.789'), decimal.Decimal('1234.5678'))]


def test_long_values(cursor):
    """Values that are copied and values that are not, in the same rows."""
    length = "CASE n % 3 WHEN 0 THEN {0} WHEN 1 THEN {0} + 1 ELSE 5 END".format(MAX_COPIED_VALUE)
    cursor.execute(numbers(30, f"n, REPLICATE(CAST(CHAR(64 + n) AS varchar(max)), {length}), -n"))
    lengths = {0: MAX_COPIED_VALUE, 1: MAX_COPIED_VALUE + 1, 2: 5}
    assert cursor.fetchall() == [(n, chr(64 + n) * lengths[n % 3], -n) for n in range(1, 31)]


def test_more_than_one_block_of_bytes(cursor):
    """The size of the values ends the blocks, not the number of rows."""
    cursor.execute(numbers(300, "n, REPLICATE(CHAR(65 + n % 26), 8000)"))
    assert cursor.fetchall() == [(n, chr(65 + n % 26) * 8000) for n in range(1, 301)]


def test_rows_as_dicts():
    with pymssqlconn(as_dict=True) as conn:
        cursor = conn.cursor()
        create_numbers(cursor)
        cursor.execute(numbers(300, "n, 'x' AS s, NULL AS missing"))
        expected = [{'n': n, 's': 'x', 'missing': None} for n in range(1, 301)]
        assert cursor.fetchmany(10) == expected[:10]
        assert cursor.fetchall() == expected[10:]


@pytest.mark.parametrize('row', [2, BLOCK_ROWS, BLOCK_ROWS + 1, BLOCK_ROWS + 2, 600])
@pytest.mark.parametrize('size', [None, 100])
def test_server_error_inside_a_result(cursor, row, size):
    cursor.execute(numbers(1000, f"n, 1 / (n - {row}) AS q"))
    fetched = 0
    with pytest.raises(pymssql.OperationalError) as error:
        while True:
            fetched += len(cursor.fetchall() if size is None else cursor.fetchmany(size))
    assert error.value.args[0] == 8134  # Divide by zero.
    # Only full parts that end before the error are returned.
    assert fetched == (0 if size is None else (row - 1) // size * size)
    cursor.execute('SELECT 7')
    assert cursor.fetchall() == [(7,)]


@pytest.fixture
def bad_numbers(monkeypatch):
    """Return a set of numbers that cannot be converted when selected as AS_GUID."""
    bad = set()

    def convert(bytes_le):
        n = int.from_bytes(bytes_le[-4:], 'big')
        if n in bad:
            raise ValueError(f"bad value {n}")
        return n

    # The driver calls uuid.UUID for every uniqueidentifier.
    monkeypatch.setattr(uuid, 'UUID', convert)
    return bad


AS_GUID = "CAST(CAST(n AS binary(16)) AS uniqueidentifier)"


@pytest.mark.parametrize('fetch', [
    pytest.param(lambda cursor: [cursor.fetchone()], id='fetchone'),
    pytest.param(lambda cursor: cursor.fetchmany(300), id='fetchmany'),
    pytest.param(lambda cursor: cursor.fetchall(), id='fetchall'),
    pytest.param(lambda cursor: [next(cursor)], id='next'),
])
@pytest.mark.parametrize('row', [1, 2, BLOCK_ROWS, BLOCK_ROWS + 1])
def test_continue_after_a_bad_value(cursor, bad_numbers, row, fetch):
    """Only the rows up to the bad value are lost, not the rest of its block."""
    bad_numbers.add(row)
    cursor.execute(numbers(600, AS_GUID))
    with pytest.raises(ValueError, match=f"bad value {row}$"):
        cursor.fetchall()
    rows = fetch(cursor)
    assert rows[0] == (row + 1,)
    rows += cursor.fetchall()
    assert rows == [(n,) for n in range(row + 1, 601)]
    assert cursor.rowcount == 600


def test_several_bad_values_in_a_block(cursor, bad_numbers):
    bad_numbers.update([2, 3, 10])
    cursor.execute(numbers(12, AS_GUID))
    for row in [2, 3, 10]:
        with pytest.raises(ValueError, match=f"bad value {row}$"):
            cursor.fetchmany(100)
    assert cursor.fetchmany(1) == [(11,)]
    assert cursor.fetchmany(100) == [(12,)]
    assert cursor.fetchmany(100) == []


def test_bad_value_in_the_last_row(cursor, bad_numbers):
    bad_numbers.add(5)
    cursor.execute(numbers(5, AS_GUID) + "; SELECT 'second'")
    with pytest.raises(ValueError):
        cursor.fetchall()
    assert cursor.fetchone() is None
    assert cursor.nextset()
    assert cursor.fetchall() == [('second',)]


def test_server_error_after_a_bad_value(cursor, bad_numbers):
    """Each error is raised at its own row, although both are in one block."""
    bad_numbers.add(2)
    cursor.execute(numbers(100, f"{AS_GUID}, 1 / (n - 5) AS q"))
    with pytest.raises(ValueError):
        cursor.fetchall()
    assert [cursor.fetchone()[0], cursor.fetchone()[0]] == [3, 4]
    with pytest.raises(pymssql.OperationalError) as error:
        cursor.fetchone()
    assert error.value.args[0] == 8134  # Divide by zero.
    cursor.execute('SELECT 7')
    assert cursor.fetchall() == [(7,)]


def test_nextset_raises_the_server_error_after_a_bad_value(cursor, bad_numbers):
    bad_numbers.add(2)
    cursor.execute(numbers(100, f"{AS_GUID}, 1 / (n - 5) AS q"))
    with pytest.raises(ValueError):
        cursor.fetchall()
    with pytest.raises(pymssql.OperationalError) as error:
        cursor.nextset()
    assert error.value.args[0] == 8134


def test_nextset_after_a_bad_value(cursor, bad_numbers):
    bad_numbers.add(2)
    cursor.execute(numbers(1000, AS_GUID) + "; SELECT 'second'")
    with pytest.raises(ValueError):
        cursor.fetchall()
    assert cursor.nextset()
    assert cursor.fetchall() == [('second',)]


@pytest.mark.parametrize('count', [5, 1000])
def test_new_query_after_a_bad_value(cursor, bad_numbers, count):
    """The rest of the block must not show up in the result of the next query."""
    bad_numbers.add(2)
    cursor.execute(numbers(count, AS_GUID))
    with pytest.raises(ValueError):
        cursor.fetchall()
    cursor.execute('SELECT 7')
    assert cursor.fetchall() == [(7,)]


def test_close_after_a_bad_value(bad_numbers):
    bad_numbers.add(2)
    with pymssqlconn(autocommit=True) as conn:
        cursor = conn.cursor()
        create_numbers(cursor)
        cursor.execute(numbers(5, AS_GUID))
        with pytest.raises(ValueError):
            cursor.fetchall()
    with pytest.raises(pymssql.InterfaceError):
        cursor.fetchall()


def test_query_timeout_after_a_bad_value(bad_numbers):
    """Setting it must not raise the server error that comes after the unread rows."""
    bad_numbers.add(2)
    with pymssqlconn(autocommit=True) as conn:
        cursor = conn.cursor()
        create_numbers(cursor)
        cursor.execute(numbers(100, f"{AS_GUID}, 1 / (n - 5) AS q"))
        with pytest.raises(ValueError):
            cursor.fetchall()
        conn._conn.query_timeout = 30
        assert conn._conn.query_timeout == 30
        assert cursor.fetchmany(2) == [(3, 0), (4, -1)]
        with pytest.raises(pymssql.OperationalError) as error:
            cursor.fetchone()
        assert error.value.args[0] == 8134  # Divide by zero.


def test_select_db_after_a_bad_value(bad_numbers):
    """It does nothing while rows are pending, and they can still be read."""
    bad_numbers.add(2)
    with pymssqlconn(autocommit=True) as conn:
        cursor = conn.cursor()
        create_numbers(cursor)
        cursor.execute(numbers(1000, AS_GUID))
        with pytest.raises(ValueError):
            cursor.fetchall()
        conn._conn.select_db('master')
        assert cursor.fetchall() == [(n,) for n in range(3, 1001)]


@pytest.mark.parametrize('count', [1, 2, BLOCK_ROWS])
def test_lastrowid_after_a_bad_value(bad_numbers, count):
    """The server sends the id after the rows; commit() must not lose it."""
    bad_numbers.add(count)
    with pymssqlconn(server_side_params=True) as conn:
        cursor = conn.cursor()
        create_numbers(cursor)
        cursor.execute("CREATE TABLE #ids (id int IDENTITY(100, 1), g uniqueidentifier)")
        cursor.execute(f"INSERT INTO #ids (g) OUTPUT inserted.g SELECT {AS_GUID} "
                       "FROM #numbers WHERE n <= %s ORDER BY n", (count,))
        with pytest.raises(ValueError):
            cursor.fetchall()
        conn.commit()
        assert cursor.lastrowid == 99 + count


def test_long_value_after_a_bad_value(cursor, bad_numbers):
    """A value that was not copied is still valid in the next call."""
    bad_numbers.add(2)
    cursor.execute(numbers(3, f"{AS_GUID}, REPLICATE(CAST('x' AS varchar(max)), "
                              f"CASE n WHEN 3 THEN {MAX_COPIED_VALUE + 1} ELSE 1 END)"))
    with pytest.raises(ValueError):
        cursor.fetchall()
    assert cursor.fetchall() == [(3, 'x' * (MAX_COPIED_VALUE + 1))]


def test_no_memory_leak(cursor):
    """Both after success and after an error."""
    good = numbers(300, "n, REPLICATE('x', 4000)")
    bad = numbers(300, "n, REPLICATE('x', 4000), 1 / (n - 290)")

    def fetch(times):
        for _ in range(times):
            cursor.execute(good)
            cursor.fetchall()
            cursor.execute(bad)
            with pytest.raises(pymssql.OperationalError):
                cursor.fetchall()
        gc.collect()
        return rss_kib()

    before = fetch(10)
    # A leak of one block per fetch would be about 1 MB, or 60 MB in all.
    assert fetch(30) - before < 10 * 1024
