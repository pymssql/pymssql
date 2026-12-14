# -*- coding: utf-8 -*-
"""
Test bulk copy.
"""

import unittest
import datetime
import uuid

import pytest

from pymssql import _mssql
from tests.helpers import drop_table, pymssqlconn


tablename = "pymssql"
simple_table = "CREATE TABLE %s (a1 INT, a2 INT, a3 INT)" % tablename
complex_table = """
    CREATE TABLE %s (
        pk_id int IDENTITY (1, 1) NOT NULL,
        uuid uniqueidentifier DEFAULT newsequentialid(),
        col_real real UNIQUE,
        col_float float,
        col_datetime datetime,
        col_bit bit,
        col_varchar varchar(50),
        col_varbinary varbinary(50)
    )
""" % tablename


@pytest.mark.mssql_server_required
class TestTypes(unittest.TestCase):
    def setUp(self):
        self.conn = pymssqlconn()
        drop_table(self.conn._conn, tablename)

    def tearDown(self):
        self.conn.close()

    def expect_simple_table_content(self, query, content):
        self.conn._conn.execute_query(query)
        assert [(row[0], row[1], row[2]) for row in self.conn._conn] == content

    def expect_row_count(self, expected_row_count):
        self.conn._conn.execute_query('select count(*) from pymssql')
        assert tuple(self.conn._conn)[0][0] == expected_row_count

    def simple_table_test(self, content, **kwargs):
        self.conn._conn.execute_non_query(simple_table)
        self.conn.bulk_copy(tablename, content, **kwargs)
        self.expect_simple_table_content('select * from pymssql', content)

    def test_simple_table_bulk_copy(self):
        self.simple_table_test([(1, 2, 3), (4, 5, 6)])

    def test_lots_of_rows_single_batch(self):
        self.conn._conn.execute_non_query(simple_table)
        self.conn.bulk_copy(tablename, [(1, 2, 3), (4, 5, 6)] * 100000, batch_size=1000000)
        self.expect_simple_table_content('select top 2 * from pymssql', [(1, 2, 3), (4, 5, 6)])
        self.expect_row_count(200000)

    def test_batches(self):
        self.conn._conn.execute_non_query(simple_table)

        self.conn.bulk_copy(tablename, [(1, 2, 3), (4, 5, 6)] * 100000, batch_size=1000)

        self.expect_simple_table_content('select top 2 * from pymssql', [(1, 2, 3), (4, 5, 6)])
        self.expect_row_count(200000)

    def test_exact_batch_size(self):
        self.conn._conn.execute_non_query(simple_table)

        self.conn.bulk_copy(tablename, [(1, 2, 3), (4, 5, 6)] * 500, batch_size=1000)

        self.expect_simple_table_content('select top 2 * from pymssql', [(1, 2, 3), (4, 5, 6)])
        self.expect_row_count(1000)

    def test_tablock_hint(self):
        self.simple_table_test([(1, 2, 3), (4, 5, 6)], tablock=True)

    def test_check_constraints_hint(self):
        self.simple_table_test([(1, 2, 3), (4, 5, 6)], check_constraints=True)

    def test_fire_triggers_hint(self):
        self.simple_table_test([(1, 2, 3), (4, 5, 6)], fire_triggers=True)

    def test_null_values(self):
        self.simple_table_test([(1, None, 3), (None, None, None), (1, 2, 3)])

    def test_column_ids(self):
        self.conn._conn.execute_non_query(simple_table)
        self.conn.bulk_copy(tablename, [(1, 2, 3), (4, 5, 6)], column_ids=[1, 3, 2])
        self.expect_simple_table_content('select * from pymssql', [(1, 3, 2), (4, 6, 5)])

    def test_too_many_columns(self):
        self.conn._conn.execute_non_query(simple_table)
        with self.assertRaises(_mssql.MSSQLDatabaseException):
            self.conn.bulk_copy(tablename, [(7, 7, 7, 7)])

    def test_bad_value(self):
        self.conn._conn.execute_non_query(simple_table)
        with self.assertRaises(_mssql.MSSQLDatabaseException):
            self.conn.bulk_copy(tablename, [("Hello", 7, 7)])

    def test_too_few_column_ids(self):
        self.conn._conn.execute_non_query(simple_table)
        caught_exception = False

        try:
            self.conn.bulk_copy(tablename, [(1, 2, 3)], column_ids=[1])
        except ValueError:
            caught_exception = True

        assert caught_exception

    def test_invalid_column_ids(self):
        self.conn._conn.execute_non_query(simple_table)
        with self.assertRaises(_mssql.MSSQLDatabaseException):
            self.conn.bulk_copy(tablename, [(1, 2, 3)], column_ids=[1, 2, 9])

    def test_complex_table(self):
        self.conn._conn.execute_non_query(complex_table)
        rows = [
            (1.2000000476837158, 3.4, datetime.datetime(year=2020, month=1, day=2, hour=3, minute=4, second=5), True, "Hello World", b'\x02\x03\x05\x07'),
            (5.599999904632568, 7.8, datetime.datetime(year=2021, month=2, day=3, hour=4, minute=5, second=6), False, "Hello World!", bytearray([2, 3, 5, 7])),
        ]
        self.conn.bulk_copy(tablename, rows, [3, 4, 5, 6, 7, 8])
        self.conn._conn.execute_query('select * from pymssql')
        assert [tuple(row[i] for i in range(2, 8)) for row in self.conn._conn] == rows

    def test_uniqueness_failure(self):
        self.conn._conn.execute_non_query(complex_table)

        rows = [
            (1.2000000476837158, 3.4, datetime.datetime(year=2020, month=1, day=2, hour=3, minute=4, second=5), True, "Hello World"),
            (1.2000000476837158, 7.8, datetime.datetime(year=2021, month=2, day=3, hour=4, minute=5, second=6), False, "Hello World!"),
        ]
        with self.assertRaises(_mssql.MSSQLDatabaseException):
            self.conn.bulk_copy(tablename, rows, [3, 4, 5, 6, 7])


@pytest.mark.mssql_server_required
class Test_968(unittest.TestCase):
    """
    Test Issue #968
    """
    tablename = "test_968"

    def setUp(self):
        self.conn = pymssqlconn()
        drop_table(self.conn._conn, self.tablename)
        self.conn._conn.execute_non_query(
            f"CREATE TABLE {self.tablename} (a INT, b VARCHAR(50), d DOUBLE PRECISION)")

    def tearDown(self):
        drop_table(self.conn._conn, self.tablename)
        self.conn.close()

    def test(self):
        rows = [(1, "foo", 1.2345)]
        self.conn.bulk_copy(self.tablename, rows)
        self.conn._conn.execute_query(f'select * from {self.tablename}')
        res = list(self.conn._conn)
        assert len(res) == 1
        assert res[0]['a'] == 1
        assert res[0]['b'] == 'foo'
        assert res[0]['d'] == 1.2345


@pytest.mark.mssql_server_required
class Test_725(unittest.TestCase):
    """
    Test Issue #725
    """
    tablename = "test_725"

    def setUp(self):
        self.conn = pymssqlconn()
        drop_table(self.conn._conn, self.tablename)
        self.conn._conn.execute_non_query(
            f"""CREATE TABLE {self.tablename} (
                name nvarchar(50) not null,
                plain_name varchar(50) not null
            )""")

    def tearDown(self):
        drop_table(self.conn._conn, self.tablename)
        self.conn.close()

    def test(self):
        col_data = [("Gord", "Gord"),
                    ("Renée", "Hello 1"),
                    ("Привет", "Hello 2"),
                    ("สวัสดีครับ", "Hello 3"),
                    ]
        self.conn.bulk_copy(self.tablename, col_data)
        self.conn._conn.execute_query(f'select * from {self.tablename}')
        res = list(self.conn._conn)
        assert len(res) == len(col_data)
        for i, (name, plain_name) in enumerate(col_data):
            assert res[i]['name'] == name
            assert res[i]['plain_name'] == plain_name

    def test_unicode_column_ids(self):
        col_data = [("Gord", "Gord"),
                    ("Renée", "Hello"),
                    ("Привет", "Hello"),
                    ("สวัสดีครับ", "Hello"),
                    ]
        col_data_reversed = [ _[::-1] for _ in col_data ]
        self.conn.bulk_copy(self.tablename, col_data_reversed, column_ids=[2, 1])
        self.conn._conn.execute_query(f'select * from {self.tablename}')
        res = list(self.conn._conn)
        assert len(res) == len(col_data)
        for i, (name, plain_name) in enumerate(col_data):
            assert res[i]['name'] == name
            assert res[i]['plain_name'] == plain_name


@pytest.mark.mssql_server_required
class Test_1021(unittest.TestCase):
    """
    Test Issue #1021
    """
    rows = [("Gord",), ("Renée",), ("Ä",)]

    def setUp(self):
        self.conn = pymssqlconn()
        # From tempdb, plain sys.columns already sees temp tables.
        self.conn._conn.execute_non_query("USE master")
        # Double-quoted identifiers are delimiters only while this is ON.
        self.conn._conn.execute_non_query("SET QUOTED_IDENTIFIER ON")

    def tearDown(self):
        self.conn.close()

    def assert_temp_table_contents(self, table_name, rows, copy_name=None):
        self.conn._conn.execute_non_query(f"CREATE TABLE {table_name} (name NVARCHAR(50) NOT NULL)")
        self.conn.bulk_copy(copy_name if copy_name is not None else table_name, rows)
        self.conn._conn.execute_query(f"SELECT name FROM {table_name}")
        res = list(self.conn._conn)
        assert [(row['name'],) for row in res] == rows

    def test_local_temp_table(self):
        self.assert_temp_table_contents("#temp_1021_local", self.rows)

    def test_global_temp_table(self):
        self.assert_temp_table_contents(f"##temp_1021_global_{uuid.uuid4().hex[:8]}", self.rows)

    def test_bracketed_temp_table(self):
        self.assert_temp_table_contents("[#temp_1021_bracketed]", self.rows)

    def test_tempdb_qualified_temp_table(self):
        self.assert_temp_table_contents("#temp_1021_qual", self.rows, "tempdb..#temp_1021_qual")

    def test_bytes_temp_table(self):
        self.assert_temp_table_contents("#temp_1021_bytes", self.rows, b"#temp_1021_bytes")

    def test_schema_qualified_temp_table(self):
        self.assert_temp_table_contents("dbo.#temp_1021_schema", self.rows)

    def test_quoted_temp_table(self):
        self.assert_temp_table_contents('"#temp_1021_quoted"', self.rows)

    def test_quoted_schema_qualified_temp_table(self):
        self.assert_temp_table_contents('"dbo"."#temp_1021_quoted_schema"', self.rows)

    def test_bracketed_schema_qualified_temp_table(self):
        self.assert_temp_table_contents("[dbo].[#temp_1021_bracket_schema]", self.rows)

    def test_schema_qualified_copy_name(self):
        self.assert_temp_table_contents("#temp_1021_schema_copy", self.rows, "dbo.#temp_1021_schema_copy")

    def test_quoted_copy_name(self):
        self.assert_temp_table_contents("#temp_1021_quoted_copy", self.rows, '"#temp_1021_quoted_copy"')

    def test_quoted_schema_copy_name(self):
        self.assert_temp_table_contents("#temp_1021_both_copy", self.rows, '"dbo"."#temp_1021_both_copy"')

    def test_schema_qualified_global_temp_table(self):
        suffix = uuid.uuid4().hex[:8]
        self.assert_temp_table_contents(f"dbo.##temp_1021_schema_{suffix}", self.rows)

    def test_quoted_global_temp_table(self):
        suffix = uuid.uuid4().hex[:8]
        self.assert_temp_table_contents(f'"##temp_1021_quoted_{suffix}"', self.rows)


@pytest.mark.mssql_server_required
def test_bulk_copy_other_database():
    with pymssqlconn() as conn:
        database = conn._conn.execute_scalar("SELECT QUOTENAME(DB_NAME())")
        table = f"{database}.dbo.test_bulk_copy_other_db"
        conn._conn.execute_non_query(f"CREATE TABLE {table} (id INT IDENTITY, name NVARCHAR(50))")
        conn._conn.execute_non_query("USE master")
        rows = [(1000, "Привет")]
        conn.bulk_copy(table, rows)
        conn._conn.execute_query(f"SELECT id, name FROM {table}")
        assert [(row['id'], row['name']) for row in conn._conn] == rows


@pytest.mark.mssql_server_required
class Test_814(unittest.TestCase):
    """
    Test Issue #814
    """
    tablename = "test_814"

    def setUp(self):
        self.conn = pymssqlconn()
        drop_table(self.conn._conn, self.tablename)
        self.conn._conn.execute_non_query(
            f"""CREATE TABLE {self.tablename} (
                col1 INT IDENTITY NOT NULL,
                col2 INT NOT NULL
            )""")

    def tearDown(self):
        drop_table(self.conn._conn, self.tablename)
        self.conn.close()

    def test(self):
        col_data = [ (1000, 1), (1001, 2) ]
        self.conn.bulk_copy(self.tablename, col_data, [1,2])
        self.conn._conn.execute_query(f'select * from {self.tablename}')
        res = list(self.conn._conn)
        print(f"{res=}")
        assert len(res) == len(col_data)
        for i, (col1, col2) in enumerate(col_data):
            assert res[i]['col1'] == col1
            assert res[i]['col2'] == col2


@pytest.mark.mssql_server_required
class Test_814_temp(unittest.TestCase):
    """KEEPIDENTITY on session and global temp table identity columns."""

    def setUp(self):
        self.conn = pymssqlconn()
        # From tempdb, plain sys.columns already sees temp tables.
        self.conn._conn.execute_non_query("USE master")

    def tearDown(self):
        self.conn.close()

    def _roundtrip(self, tablename):
        self.conn._conn.execute_non_query(
            f"""CREATE TABLE {tablename} (
                col1 INT IDENTITY NOT NULL,
                col2 INT NOT NULL
            )""")
        col_data = [(1000, 1), (1001, 2)]
        self.conn.bulk_copy(tablename, col_data, [1, 2])
        self.conn._conn.execute_query(f'select * from {tablename} order by col1')
        res = list(self.conn._conn)
        assert len(res) == len(col_data)
        for i, (col1, col2) in enumerate(col_data):
            assert res[i]['col1'] == col1
            assert res[i]['col2'] == col2

    def test_local_temp(self):
        self._roundtrip("#test_814")

    def test_global_temp(self):
        self._roundtrip(f"##test_814_{uuid.uuid4().hex[:8]}")

    def test_quoted_schema_qualified(self):
        self.conn._conn.execute_non_query("SET QUOTED_IDENTIFIER ON")
        self._roundtrip('"dbo"."#test_814_quoted"')


@pytest.mark.mssql_server_required
class Test_912(unittest.TestCase):
    """
    Test Issue #912
    """
    tablename = "test_912"

    def setUp(self):
        self.conn = pymssqlconn()
        drop_table(self.conn._conn, self.tablename)
        self.conn._conn.execute_non_query(
            f"""CREATE TABLE {self.tablename} (
                id INT PRIMARY KEY IDENTITY(1, 1),
                col0 INT NOT NULL,
                col1 INT DEFAULT 1
            )""")

    def tearDown(self):
        drop_table(self.conn._conn, self.tablename)
        self.conn.close()

    def test(self):
        col_data = [(1,), (2,), (3,)]
        self.conn.bulk_copy(self.tablename, col_data, column_ids=[2])
        self.conn._conn.execute_query(f'select * from {self.tablename}')
        res = list(self.conn._conn)
        assert len(res) == len(col_data)
        for i, (col0,) in enumerate(col_data):
            assert res[i]['id'] == i + 1
            assert res[i]['col0'] == col0
            assert res[i]['col1'] == 1


@pytest.mark.mssql_server_required
class TestDate:
    """Bulk copy of datetime.date into temporal and character columns."""

    tablename = "test_bulk_copy_date"
    midnight = datetime.datetime(2024, 6, 15)

    @pytest.fixture
    def conn(self):
        with pymssqlconn() as conn:
            yield conn

    @pytest.fixture
    def date_table(self, conn):
        drop_table(conn._conn, self.tablename)
        conn._conn.execute_non_query(
            f"""CREATE TABLE {self.tablename} (
                d DATE NULL,
                dt DATETIME NULL,
                dt2 DATETIME2 NULL,
                sdt SMALLDATETIME NULL,
                s VARCHAR(30) NULL
            )""")
        yield self.tablename
        drop_table(conn._conn, self.tablename)

    def fetch(self, conn):
        conn._conn.execute_query(f"SELECT d, dt, dt2, sdt, s FROM {self.tablename}")
        rows = list(conn._conn)
        assert len(rows) == 1
        return rows[0]

    @pytest.mark.parametrize('column_id, name, expected', (
        (1, 'd', midnight.date()),
        (2, 'dt', midnight),
        (3, 'dt2', midnight),
        (4, 'sdt', midnight),
        (5, 's', '2024-06-15'),
    ))
    def test_date_into_every_column(self, conn, date_table, column_id, name, expected):
        conn.bulk_copy(date_table, [(self.midnight.date(),)], column_ids=[column_id])
        assert self.fetch(conn)[name] == expected

    @pytest.mark.parametrize('value', (
        datetime.date(1753, 1, 1),
        datetime.date(1900, 1, 1),
        datetime.date(2024, 2, 29),
        datetime.date(9999, 12, 31),
    ))
    def test_date_range(self, conn, date_table, value):
        conn.bulk_copy(date_table, [(value,)], column_ids=[1])
        assert self.fetch(conn)['d'] == value

    @pytest.mark.parametrize('value', (datetime.date(1, 1, 1), datetime.date(1752, 12, 31)))
    @pytest.mark.parametrize('column_id', (1, 2, 3, 4))
    def test_date_before_1753(self, conn, date_table, value, column_id):
        with pytest.raises(ValueError, match="1753-01-01"):
            conn.bulk_copy(date_table, [(value,)], column_ids=[column_id])
        assert conn._conn.execute_scalar(f"SELECT COUNT(*) FROM {date_table}") == 0

    @pytest.mark.parametrize('autocommit', (False, True))
    @pytest.mark.parametrize('valid_rows', (1, 2, 3))
    def test_date_before_1753_across_batches(self, conn, autocommit, valid_rows):
        # Keep the table alive independently of the writer's transaction.
        table = f"##bulk_dates_{uuid.uuid4().hex}"
        conn.autocommit(True)
        conn._conn.execute_non_query(f"CREATE TABLE {table} (d DATE NOT NULL)")
        dates = [datetime.date(2024, 1, day) for day in range(1, valid_rows + 1)]
        rows = [(d,) for d in dates] + [(datetime.date(1752, 12, 31),)]
        with pymssqlconn(autocommit=autocommit) as writer:
            with pytest.raises(ValueError, match="1753-01-01"):
                writer.bulk_copy(table, rows, batch_size=2)

        # Only a complete, autocommitted batch should survive closing the writer.
        expected = dates[:2] if autocommit and valid_rows >= 2 else []
        conn._conn.execute_query(f"SELECT d FROM {table} ORDER BY d")
        assert [row['d'] for row in conn._conn] == expected

    def test_date_before_1753_into_varchar(self, conn, date_table):
        values = [datetime.date(1, 1, 1), datetime.date(1752, 12, 31)]
        conn.bulk_copy(date_table, [(v,) for v in values], column_ids=[5])
        conn._conn.execute_query(f"SELECT s FROM {date_table} ORDER BY s")
        assert [row['s'] for row in conn._conn] == [v.isoformat() for v in values]

    def test_date_before_1753_after_dropped_column(self, conn):
        conn._conn.execute_non_query(
            "CREATE TABLE #dates (unused INT, d DATE, s VARCHAR(10)); "
            "ALTER TABLE #dates DROP COLUMN unused")
        early = datetime.date(1752, 12, 31)
        cutoff = datetime.date(1753, 1, 1)
        conn.bulk_copy('#dates', [(early, cutoff)], column_ids=[2, 1])
        assert conn._conn.execute_scalar("SELECT s FROM #dates") == early.isoformat()
        with pytest.raises(ValueError, match="1753-01-01"):
            conn.bulk_copy('#dates', [(early, None)])

    def test_datetime_keeps_its_time(self, conn, date_table):
        value = datetime.datetime(2024, 6, 15, 3, 4, 5)
        conn.bulk_copy(date_table, [(value, value)], column_ids=[2, 3])
        row = self.fetch(conn)
        assert row['dt'] == value
        assert row['dt2'] == value

    def test_none(self, conn, date_table):
        conn.bulk_copy(date_table, [(None,)], column_ids=[1])
        assert self.fetch(conn)['d'] is None
