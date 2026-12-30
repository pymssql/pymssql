# -*- coding: utf-8 -*-
"""
Test bulk copy.
"""

import unittest
import datetime
import decimal
import threading
import time
import uuid

import pytest

import pymssql
from pymssql import _mssql, _pymssql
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
class TestEmptyValues(unittest.TestCase):
    """Empty strings and binary values must not be stored as NULL."""

    tablename = "test_bulk_copy_empty"

    def setUp(self):
        self.conn = pymssqlconn()
        drop_table(self.conn._conn, self.tablename)

    def tearDown(self):
        drop_table(self.conn._conn, self.tablename)
        self.conn.close()

    def roundtrip(self, column, values, tablename=None):
        tablename = tablename or self.tablename
        self.conn._conn.execute_non_query(
            f"CREATE TABLE {tablename} (id INT NOT NULL, v {column})")
        rows = list(enumerate(values))
        self.conn.bulk_copy(tablename, rows)
        self.conn._conn.execute_query(f"SELECT v FROM {tablename} ORDER BY id")
        return [row['v'] for row in self.conn._conn]

    def test_varchar(self):
        assert self.roundtrip("VARCHAR(10) NULL", [""]) == [""]

    def test_nvarchar(self):
        assert self.roundtrip("NVARCHAR(10) NULL", [""]) == [""]

    def test_varchar_max(self):
        assert self.roundtrip("VARCHAR(MAX) NULL", [""]) == [""]

    def test_nvarchar_max(self):
        assert self.roundtrip("NVARCHAR(MAX) NULL", [""]) == [""]

    def test_nvarchar_temp_table(self):
        assert self.roundtrip("NVARCHAR(10) NULL", [""], "#test_bulk_copy_empty") == [""]

    def test_not_null_column(self):
        assert self.roundtrip("VARCHAR(10) NOT NULL", [""]) == [""]

    def test_column_default_not_applied(self):
        assert self.roundtrip("VARCHAR(10) NULL DEFAULT 'dflt'", [""]) == [""]

    def test_varbinary(self):
        assert self.roundtrip("VARBINARY(10) NULL", [b""]) == [b""]

    def test_varbinary_max(self):
        assert self.roundtrip("VARBINARY(MAX) NULL", [b""]) == [b""]

    def test_bytearray(self):
        assert self.roundtrip("VARBINARY(10) NULL", [bytearray()]) == [b""]

    def test_none_is_still_null(self):
        assert self.roundtrip("VARCHAR(10) NULL", [None]) == [None]

    def test_none_uses_column_default(self):
        assert self.roundtrip("VARCHAR(10) NULL DEFAULT 'dflt'", [None]) == ["dflt"]

    def test_mixed_strings(self):
        values = ["a", "", None, " ", "abc", ""]
        assert self.roundtrip("VARCHAR(10) NULL", values) == values

    def test_mixed_binary(self):
        values = [b"\x00\x01", b"", None, b"\x00", b""]
        assert self.roundtrip("VARBINARY(10) NULL", values) == values


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("column_ids", [None, [4, 3, 2, 1]])
def test_bulk_copy_hidden_period_columns(column_ids):
    with pymssqlconn() as conn:
        if conn._conn.execute_scalar("SELECT COL_LENGTH('sys.columns', 'is_hidden')") is None:
            pytest.skip("hidden period columns require SQL Server 2016 or later")
        conn._conn.execute_non_query("""
            CREATE TABLE lookup_hidden (
                id INT IDENTITY PRIMARY KEY,
                valid_from DATETIME2 GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
                valid_to DATETIME2 GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
                name NVARCHAR(50) NOT NULL,
                recorded_at DATETIME2 NOT NULL,
                trade_date DATE NOT NULL,
                PERIOD FOR SYSTEM_TIME (valid_from, valid_to)
            ) WITH (SYSTEM_VERSIONING = ON)
        """)
        # name is column_id 4 but BCP position 2. Encoding position 4 as
        # Unicode instead corrupts both the name and the date sent as text.
        recorded_at = datetime.datetime(2024, 2, 29, 12, 34, 56)
        row = (1000, "Привет", recorded_at, "20240229")
        conn.bulk_copy("lookup_hidden", [row[::-1] if column_ids else row], column_ids)
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM lookup_hidden WHERE valid_from < valid_to")
            assert cursor.fetchall() == [(1000, "Привет", recorded_at, recorded_at.date())]


DESCRIBE_FUNCTION = "dm_exec_describe_first_result_set"


@pytest.mark.mssql_server_required
class TestColumnLookup:
    """bulk_copy() finds Unicode and identity columns however the table is named.

    Runs with the lookup for SQL Server 2012 and later and with the one for older
    servers, which is selected by looking for a function that does not exist.
    """
    rows = [(1000, "Привет"), (1001, "Ä")]

    @pytest.fixture(params=["describe", "sys_columns"])
    def lookup(self, request, monkeypatch):
        sql = _pymssql._BULK_COPY_COLUMNS_SQL
        assert DESCRIBE_FUNCTION in sql
        if request.param == "sys_columns":
            monkeypatch.setattr(_pymssql, "_BULK_COPY_COLUMNS_SQL",
                                sql.replace(DESCRIBE_FUNCTION, "no_such_function"))
        return request.param

    @pytest.fixture
    def conn(self, lookup):
        # Tables and schemas are rolled back on close.
        with pymssqlconn() as conn:
            if lookup == "describe" and conn._conn.execute_scalar(
                    "SELECT OBJECT_ID(%s)", f"sys.{DESCRIBE_FUNCTION}") is None:
                pytest.skip("needs SQL Server 2012 or later")
            yield conn

    def check(self, conn, create_name, copy_name=None, column_ids=None):
        conn.bulk_copy(copy_name or create_name, self.rows, column_ids)
        conn._conn.execute_query(f"SELECT id, name FROM {create_name} ORDER BY id")
        assert [(row['id'], row['name']) for row in conn._conn] == self.rows

    def create(self, conn, name):
        conn._conn.execute_non_query(f"CREATE TABLE {name} (id INT IDENTITY, name NVARCHAR(50))")

    @pytest.mark.parametrize("name", [
        "#lookup", "[#lookup]", '"#lookup"', "dbo.#lookup", '"dbo"."#lookup"',
        "tempdb..#lookup", "tempdb.dbo.[#lookup]", b"dbo.#lookup",
    ])
    def test_temp_table(self, conn, name):
        self.create(conn, "#lookup")
        self.check(conn, "#lookup", name)

    def test_delimiters_in_name(self, conn):
        self.create(conn, "[#lookup]].x]")
        self.check(conn, "[#lookup]].x]", 'dbo."#lookup].x"')

    def test_other_schema(self, conn):
        conn._conn.execute_non_query("CREATE SCHEMA lookup_schema")
        for name in ("lookup_schema.orders", "lookup_schema.#orders"):
            self.create(conn, name)
            self.check(conn, name)

    @pytest.mark.parametrize("table, name", [
        ("#lookup", " #lookup "),
        ("#lookup", "dbo . #lookup"),
        ("#lookup", "dbo. [#lookup] "),
        ("dbo.lookup_spaces", "dbo . lookup_spaces"),
    ])
    def test_spaces(self, conn, lookup, table, name):
        self.create(conn, table)
        if lookup == "describe":
            self.check(conn, table, name)
        else:
            # OBJECT_ID() does not accept these names.
            with pytest.raises(pymssql.ProgrammingError, match="Cannot determine the columns"):
                conn.bulk_copy(name, self.rows)
            assert conn._conn.execute_scalar(f"SELECT COUNT(*) FROM {table}") == 0

    def test_placeholders_in_database_name(self, conn):
        if conn._conn.execute_scalar("SELECT HAS_PERMS_BY_NAME(NULL, NULL, 'CREATE ANY DATABASE')") == 0:
            pytest.skip("requires CREATE ANY DATABASE permission")

        conn.autocommit(True)
        database = f"[pymssql_test_{uuid.uuid4().hex[:8]}.%d%s]"
        conn._conn.execute_non_query(f"CREATE DATABASE {database}")
        try:
            self.create(conn, f"{database}.dbo.orders")
            self.check(conn, f"{database}.dbo.orders")
        finally:
            conn._conn.execute_non_query(f"DROP DATABASE {database}")

    @pytest.mark.parametrize("column_ids", [None, [1, 2]])
    def test_dropped_column(self, conn, column_ids):
        conn._conn.execute_non_query(
            "CREATE TABLE lookup_dropped (junk INT, id INT IDENTITY, name NVARCHAR(50))")
        conn._conn.execute_non_query("ALTER TABLE lookup_dropped DROP COLUMN junk")
        self.check(conn, "lookup_dropped", column_ids=column_ids)

    def test_tds_7_2_types(self, lookup):
        # SQL Server describes these columns as nvarchar before TDS 7.3.
        day = datetime.date(1752, 12, 31)
        dt = datetime.datetime(1752, 12, 31, 23, 59, 59, 123456)
        with pymssqlconn(tds_version='7.2') as conn:
            database = conn._conn.execute_scalar("SELECT QUOTENAME(DB_NAME())")
            for sql in (
                # The primary key is not in the view, and the dropped column
                # makes column_id differ from the position.
                "CREATE TABLE dbo.old_tds (junk INT, id INT IDENTITY PRIMARY KEY, "
                "d DATE, dt2 DATETIME2, s DATE, t TIME, n NVARCHAR(10))",
                "ALTER TABLE dbo.old_tds DROP COLUMN junk",
                "CREATE VIEW dbo.old_tds_view AS SELECT n, d AS renamed, dt2, s, t FROM dbo.old_tds",
                "USE master",
            ):
                conn._conn.execute_non_query(sql)
            table = f"{database}.dbo.old_tds"
            conn.bulk_copy(table, [(1000, day, dt, "1752-12-31", "01:02:03", "Привет")])
            conn.bulk_copy(f"{table}_view", [("Привет", day, dt, "1752-12-31", "01:02:03")])
            for value, column_id in ((day, 6), (dt, 2), (dt, 5)):
                with pytest.raises(TypeError, match=f"Column {column_id}: "):
                    conn.bulk_copy(table, [(value,)], column_ids=[column_id])
            assert conn._conn.execute_scalar(f"""
                SELECT COUNT(*) FROM {table}
                WHERE d = '17521231' AND s = '17521231' AND t = '01:02:03'
                  AND dt2 = '1752-12-31T23:59:59.123456' AND n = N'Привет'
            """) == 2

    def test_missing_table(self, conn):
        with pytest.raises(_mssql.MSSQLDatabaseException, match="Invalid object name"):
            conn.bulk_copy("no_such_table", self.rows)


@pytest.mark.mssql_server_required
class TestDate:
    """Bulk copy of Python dates, datetimes and times."""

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
                s VARCHAR(30) NULL,
                dto DATETIMEOFFSET NULL,
                ns NVARCHAR(30) NULL,
                t TIME NULL,
                c CHAR(30) NULL
            )""")
        yield self.tablename
        drop_table(conn._conn, self.tablename)

    def fetch(self, conn):
        conn._conn.execute_query(f"SELECT d, dt, dt2, sdt, dto FROM {self.tablename}")
        rows = list(conn._conn)
        assert len(rows) == 1
        return rows[0]

    @pytest.mark.parametrize('value', (
        datetime.date(1, 1, 1),
        datetime.date(1752, 12, 31),
        datetime.date(1753, 1, 1),
        datetime.date(1900, 1, 1),
        datetime.date(2024, 2, 29),
        datetime.date(9999, 12, 31),
    ))
    def test_date_range(self, conn, date_table, value):
        conn.bulk_copy(date_table, [(value,)], column_ids=[1])
        assert self.fetch(conn)['d'] == value

    @pytest.mark.parametrize('value, column_id', [
        (value, column_id)
        for value, columns in (
            (midnight.date(), (2, 3, 4, 5, 6, 7, 8, 9)),
            (midnight.replace(hour=12), (1, 5, 6, 7, 8, 9)),
            (midnight.replace(tzinfo=datetime.timezone.utc), (2, 3, 4)),
            (datetime.time(10, 20, 30), (1, 2, 3, 4, 5, 6, 7, 9)),
            (datetime.time(10, 20, 30, tzinfo=datetime.timezone.utc), (6, 8)),
        )
        for column_id in columns
    ])
    def test_incompatible_column(self, conn, date_table, value, column_id):
        with pytest.raises(TypeError, match=f"Column {column_id}"):
            conn.bulk_copy(date_table, [(value,)], column_ids=[column_id])
        assert conn._conn.execute_scalar(f"SELECT COUNT(*) FROM {date_table}") == 0

    def test_sequence_checked_before_first_batch(self, conn):
        conn.autocommit(True)
        conn._conn.execute_non_query("CREATE TABLE #preflight (dt DATETIME)")
        with pytest.raises(TypeError, match="Column 1"):
            conn.bulk_copy('#preflight', [(self.midnight,), (self.midnight.date(),)], batch_size=1)
        assert conn._conn.execute_scalar("SELECT COUNT(*) FROM #preflight") == 0

    @pytest.mark.parametrize('autocommit', (False, True))
    @pytest.mark.parametrize('valid_rows', (1, 2, 3))
    def test_date_mismatch_across_batches(self, conn, autocommit, valid_rows):
        # Keep the table alive independently of the writer's transaction.
        table = f"##bulk_dates_{uuid.uuid4().hex}"
        conn.autocommit(True)
        conn._conn.execute_non_query(f"CREATE TABLE {table} (d DATETIME NOT NULL)")
        dates = [datetime.datetime(2024, 1, day) for day in range(1, valid_rows + 1)]
        rows = [(d,) for d in dates] + [(self.midnight.date(),)]
        with pymssqlconn(autocommit=autocommit) as writer:
            with pytest.raises(TypeError, match="Column 1"):
                writer.bulk_copy(table, iter(rows), batch_size=2)

        # Only a complete, autocommitted batch should survive closing the writer.
        expected = dates[:2] if autocommit and valid_rows >= 2 else []
        conn._conn.execute_query(f"SELECT d FROM {table} ORDER BY d")
        assert [row['d'] for row in conn._conn] == expected

    def test_date_before_1753_after_dropped_column(self, conn):
        conn._conn.execute_non_query(
            "CREATE TABLE #dates (unused INT, d DATE, s VARCHAR(10), dt DATETIME); "
            "ALTER TABLE #dates DROP COLUMN unused")
        early = datetime.date(1752, 12, 31)
        conn.bulk_copy('#dates', [(early.isoformat(), early)], column_ids=[2, 1])
        assert conn._conn.execute_scalar("SELECT s FROM #dates") == early.isoformat()
        assert conn._conn.execute_scalar("SELECT d FROM #dates") == early
        with pytest.raises(TypeError, match="Column 3"):
            conn.bulk_copy('#dates', [(early,)], column_ids=[3])

    def test_datetime_keeps_its_time(self, conn, date_table):
        value = datetime.datetime(2024, 6, 15, 3, 4, 5, 123456)
        conn.bulk_copy(date_table, [(value, value)], column_ids=[3, 2])
        row = self.fetch(conn)
        assert row['dt'] == value.replace(microsecond=123000)
        assert row['dt2'] == value

    @pytest.mark.parametrize('value', (
        datetime.datetime.min,
        datetime.datetime(2024, 6, 15, 12, 0, 0, 1000),
        datetime.datetime(2024, 6, 15, 12, 0, 0, 125000),
        datetime.datetime.max,
    ))
    def test_datetime2_precision(self, conn, date_table, value):
        conn.bulk_copy(date_table, [(value,)], column_ids=[3])
        assert self.fetch(conn)['dt2'] == value

    @pytest.mark.parametrize('microsecond, expected', (
        (1666, 0), (1667, 3000), (2000, 3000), (5000, 7000), (999000, 1000000),
    ))
    def test_datetime_rounding(self, conn, date_table, microsecond, expected):
        end = self.midnight.replace(hour=23, minute=59, second=59)
        conn.bulk_copy(date_table, [(end.replace(microsecond=microsecond),)], column_ids=[2])
        assert self.fetch(conn)['dt'] == end + datetime.timedelta(microseconds=expected)

    @pytest.mark.parametrize('value, column_id', (
        (datetime.datetime(1752, 12, 31), 2),
        (datetime.datetime.max, 2),
        (datetime.datetime(1899, 12, 31), 4),
        (datetime.datetime(2079, 6, 7), 4),
        (midnight.replace(second=1), 4),
        (midnight.replace(microsecond=1), 4),
        (midnight.replace(tzinfo=datetime.timezone(datetime.timedelta(seconds=30))), 6),
        (midnight.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=15))), 6),
        (datetime.datetime.min.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=1))), 6),
    ))
    def test_invalid_datetime(self, conn, date_table, value, column_id):
        with pytest.raises(ValueError, match=f"Column {column_id}"):
            conn.bulk_copy(date_table, [(value,)], column_ids=[column_id])

    @pytest.mark.parametrize('value', (
        datetime.datetime(1900, 1, 1), datetime.datetime(2079, 6, 6, 23, 59),
    ))
    def test_smalldatetime(self, conn, date_table, value):
        conn.bulk_copy(date_table, [(value,)], column_ids=[4])
        assert self.fetch(conn)['sdt'] == value

    @pytest.mark.parametrize('minutes', (330, -480, 0))
    def test_datetimeoffset(self, conn, date_table, minutes):
        tz = datetime.timezone(datetime.timedelta(minutes=minutes))
        value = self.midnight.replace(hour=23 if minutes < 0 else 1, microsecond=125456, tzinfo=tz)
        conn.bulk_copy(date_table, [(value,)], column_ids=[6])
        actual = self.fetch(conn)['dto']
        assert actual == value
        assert actual.utcoffset() == value.utcoffset()

    def test_tds_7_2(self):
        with pymssqlconn(tds_version='7.2') as conn:
            conn._conn.execute_non_query("CREATE TABLE #old_tds (d DATE, dt DATETIME2, dto DATETIMEOFFSET)")
            dt = datetime.datetime(1752, 12, 31, 23, 59, 59, 123456)
            dto = dt.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=-4)))
            conn.bulk_copy('#old_tds', [(dt.date(), dt, dto)])
            assert conn._conn.execute_scalar("""
                SELECT COUNT(*) FROM #old_tds
                WHERE d = '17521231' AND dt = '1752-12-31T23:59:59.123456'
                  AND dto = '1752-12-31T23:59:59.123456-04:00' AND DATEPART(tzoffset, dto) = -240
            """) == 1

    @pytest.mark.parametrize('scale', range(8))
    def test_tds_7_2_scale(self, scale):
        tz = datetime.timezone(datetime.timedelta(hours=-4))
        values = [
            datetime.datetime(2024, 6, 15, 23, 59, 59, microsecond)
            for microsecond in (0, 120000, 123456, 499999, 500000, 999999)
        ]
        with pymssqlconn(tds_version='7.2') as conn:
            conn._conn.execute_non_query(
                f"CREATE TABLE #scale (id INT, dt DATETIME2({scale}), dto DATETIMEOFFSET({scale}))")
            conn.bulk_copy('#scale', [(i, v, v.replace(tzinfo=tz)) for i, v in enumerate(values)])
            for i, v in enumerate(values):
                text = v.isoformat(timespec='microseconds')
                assert conn._conn.execute_scalar(f"""
                    SELECT COUNT(*) FROM #scale
                    WHERE id = {i} AND dt = CAST('{text}' AS DATETIME2({scale}))
                      AND dto = CAST('{text}-04:00' AS DATETIMEOFFSET({scale}))
                      AND DATEPART(tzoffset, dto) = -240
                """) == 1, v

    def test_tds_7_2_scale_at_the_end_of_range(self):
        # Rounding up would leave the range, in local time or in UTC.
        dt = datetime.datetime.max
        dto = dt.replace(hour=19, tzinfo=datetime.timezone(datetime.timedelta(hours=-4)))
        with pymssqlconn(tds_version='7.2') as conn:
            conn._conn.execute_non_query("CREATE TABLE #end (dt DATETIME2(3), dto DATETIMEOFFSET(0))")
            conn.bulk_copy('#end', [(dt, dto)])
            assert conn._conn.execute_scalar("""
                SELECT COUNT(*) FROM #end
                WHERE dt = '9999-12-31T23:59:59.999' AND dto = '9999-12-31T19:59:59-04:00'
            """) == 1

    @pytest.mark.parametrize('tds_version', (None, '7.2'))
    @pytest.mark.parametrize('scale', range(8))
    def test_time(self, tds_version, scale):
        values = [
            datetime.time(*args) for args in (
                (0,), (1, 2, 3), (10, 20, 30, 120000), (10, 20, 30, 123456), (10, 20, 30, 499999),
                (10, 20, 30, 500000), (10, 59, 59, 999999), (23, 59, 59, 499999),
                # The server does not round past midnight.
                (23, 59, 59, 500000), (23, 59, 59, 999999),
            )
        ]
        with pymssqlconn(tds_version=tds_version) as conn:
            conn._conn.execute_non_query(f"CREATE TABLE #time (id INT, t TIME({scale}))")
            conn.bulk_copy('#time', list(enumerate(values)))
            for i, value in enumerate(values):
                text = value.isoformat(timespec='microseconds')
                assert conn._conn.execute_scalar(f"""
                    SELECT COUNT(*) FROM #time WHERE id = {i} AND t = CAST('{text}' AS TIME({scale}))
                """) == 1, value

    def test_time_tds_7_2_mismatch(self):
        value = datetime.time(10, 20, 30)
        with pymssqlconn(tds_version='7.2') as conn:
            conn._conn.execute_non_query("CREATE TABLE #time (t TIME, dt2 DATETIME2, n NVARCHAR(20))")
            for v, column_id in ((value, 2), (value, 3), (value.replace(tzinfo=datetime.timezone.utc), 1)):
                with pytest.raises(TypeError, match=f"Column {column_id}: "):
                    conn.bulk_copy('#time', [(v,)], column_ids=[column_id])

    def test_time_checked_before_first_batch(self, conn):
        conn.autocommit(True)
        conn._conn.execute_non_query("CREATE TABLE #preflight_time (t TIME)")
        value = datetime.time(10, 20, 30)
        with pytest.raises(TypeError, match="Column 1: "):
            conn.bulk_copy(
                '#preflight_time', [(value,), (value.replace(tzinfo=datetime.timezone.utc),)], batch_size=1)
        assert conn._conn.execute_scalar("SELECT COUNT(*) FROM #preflight_time") == 0

    def test_none(self, conn, date_table):
        conn.bulk_copy(date_table, [(None,)], column_ids=[1])
        assert self.fetch(conn)['d'] is None


@pytest.fixture
def text_conn():
    """Return a function that connects with a charset and creates #text."""
    connections = []

    def connect(charset="UTF-8"):
        conn = pymssqlconn(charset=charset)
        connections.append(conn)
        conn._conn.execute_non_query(
            "CREATE TABLE #text (id INT, n NVARCHAR(50), v VARCHAR(50) COLLATE Latin1_General_CI_AS)")
        return conn

    yield connect
    for conn in connections:
        conn.close()


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("charset", ["UTF-8", "CP1252", "ISO-8859-1"])
def test_bulk_copy_text_charsets(text_conn, charset):
    """Text is stored unchanged in Unicode and other columns, whatever the charset is."""
    conn = text_conn(charset)
    rows = [(1, "caf\u00e9", "caf\u00e9"), (2, "", ""), (3, None, None), (4, "x" * 50, "y" * 50)]
    conn.bulk_copy("#text", rows)
    with conn.cursor() as cursor:
        cursor.execute("SELECT id, n, v FROM #text ORDER BY id")
        assert cursor.fetchall() == rows


@pytest.mark.mssql_server_required
def test_bulk_copy_supplementary_characters(text_conn):
    """Characters outside the Basic Multilingual Plane are sent as surrogate pairs."""
    conn = text_conn()
    conn.bulk_copy("#text", [(1, "a\U0001f600\u4e2d", None)])
    with conn.cursor() as cursor:
        cursor.execute("SELECT n, CAST(n AS VARBINARY(20)) FROM #text")
        text, data = cursor.fetchone()
    assert text == "a\U0001f600\u4e2d"
    assert data == "a\U0001f600\u4e2d".encode("utf-16-le")


@pytest.mark.mssql_server_required
def test_bulk_copy_lone_surrogate(text_conn):
    """Text that is not valid Unicode raises an error and is not stored."""
    conn = text_conn()
    with pytest.raises(UnicodeEncodeError, match="surrogates not allowed"):
        conn.bulk_copy("#text", [(1, "a\ud800", None)])


@pytest.mark.mssql_server_required
def test_bulk_copy_text_outside_code_page(text_conn):
    """Text that the code page of a column does not have raises an error."""
    conn = text_conn()
    with pytest.raises(_mssql.MSSQLDatabaseException):
        conn.bulk_copy("#text", [(1, None, "\u0436")])


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("column_type", ["TINYINT", "SMALLINT", "INT", "BIGINT", "SMALLMONEY", "MONEY"])
def test_bulk_copy_decimal_to_integer_and_money(text_conn, column_type):
    """Decimals are stored in integer and money columns."""
    conn = text_conn()
    conn._conn.execute_non_query(f"CREATE TABLE #decimal (value {column_type})")
    # FreeTDS before 1.6 writes past the end of a buffer for every value.
    conn.bulk_copy("#decimal", [(decimal.Decimal(5),)] * 40)
    with conn.cursor() as cursor:
        cursor.execute("SELECT value FROM #decimal")
        assert cursor.fetchall() == [(5,)] * 40


@pytest.mark.mssql_server_required
def test_bulk_copy_dates_around_leap_days(text_conn):
    """The day number is right for each kind of year and at both ends of the range."""
    conn = text_conn()
    conn._conn.execute_non_query("CREATE TABLE #dates (d DATE, dt2 DATETIME2, s CHAR(10))")
    days = [datetime.date(1, 1, 1), datetime.date(9999, 12, 31), datetime.date(1899, 12, 31),
            datetime.date(1900, 1, 1)]
    for year in (4, 100, 400, 1600, 1700, 1900, 1999, 2000, 2023, 2024, 2100, 9996):
        march = datetime.date(year, 3, 1)
        days += [march - datetime.timedelta(days=1), march, datetime.date(year, 12, 31)]
    conn.bulk_copy("#dates", [
        (day, datetime.datetime(day.year, day.month, day.day, 1, 2, 3, 456789), day.isoformat())
        for day in days])
    with conn.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM #dates WHERE d = CONVERT(DATE, s, 23) "
                       "AND dt2 = CONVERT(DATETIME2, s + 'T01:02:03.456789', 126)")
        assert cursor.fetchone() == (len(days),)


@pytest.fixture
def copy_conn():
    conn = pymssqlconn(autocommit=True)
    yield conn
    conn.close()


@pytest.fixture
def copy_table(copy_conn):
    """A table with a constraint and a trigger, which temporary tables cannot have."""
    name = f"bulk_{uuid.uuid4().hex[:8]}"
    cursor = copy_conn.cursor()
    cursor.execute(f"CREATE TABLE {name} (a INT CHECK (a > 0), b VARCHAR(50))")
    cursor.execute(f"CREATE TABLE {name}_log (a INT)")
    cursor.execute(f"CREATE TRIGGER {name}_trigger ON {name} AFTER INSERT AS "
                   f"INSERT {name}_log SELECT a FROM inserted")
    yield name
    # The test may have closed copy_conn.
    with pymssqlconn(autocommit=True) as conn:
        conn.cursor().execute(f"DROP TABLE {name}, {name}_log")


def _rows(conn, query):
    with conn.cursor() as cursor:
        cursor.execute(query)
        return cursor.fetchall()


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("tablock", (False, True))
@pytest.mark.parametrize("check_constraints", (False, True))
@pytest.mark.parametrize("fire_triggers", (False, True))
def test_bulk_copy_hints_can_be_combined(copy_conn, copy_table, tablock, check_constraints,
                                         fire_triggers):
    hints = dict(tablock=tablock, check_constraints=check_constraints,
                 fire_triggers=fire_triggers)
    copy_conn.bulk_copy(copy_table, [(1, "x")], **hints)
    assert _rows(copy_conn, f"SELECT a FROM {copy_table}_log") == [(1,)] * fire_triggers

    if check_constraints:
        with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
            copy_conn.bulk_copy(copy_table, [(-1, "x")], **hints)
        assert excinfo.value.number == 547
    else:
        copy_conn.bulk_copy(copy_table, [(-1, "x")], **hints)


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("column_ids", (None, [1, 2, 3]))
def test_bulk_copy_rows_with_fewer_values(copy_conn, column_ids):
    copy_conn.cursor().execute("CREATE TABLE #t (a INT, b VARCHAR(MAX), c INT)")
    copy_conn.bulk_copy("#t", [(1, "A" * 3000, 7), (2,), (3, "B" * 3000, 8), (4, "C")],
                        column_ids=column_ids)
    assert _rows(copy_conn, "SELECT * FROM #t ORDER BY a") == [
        (1, "A" * 3000, 7), (2, None, None), (3, "B" * 3000, 8), (4, "C", None)]


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("rows", ([], [(1,), (2,), (3,)]))
@pytest.mark.parametrize("batch_size", (None, -1, 0, 1, 3, 1000))
def test_bulk_copy_batch_sizes(copy_conn, rows, batch_size):
    copy_conn.cursor().execute("CREATE TABLE #t (a INT)")
    copy_conn.bulk_copy("#t", iter(rows), batch_size=batch_size)
    assert _rows(copy_conn, "SELECT a FROM #t ORDER BY a") == rows


def _failing_rows(last):
    yield (1, "x")
    yield (2, "x")
    if last is None:
        raise RuntimeError("no more rows")
    yield last


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("batch_size", (1, 2, 1000))
@pytest.mark.parametrize("last, error", (
    (None, RuntimeError),
    ((object(), "x"), _mssql.MSSQLDriverException),
    (("not a number", "x"), _mssql.MSSQLDatabaseException),
    ((3, "x", 5), _mssql.MSSQLDatabaseException),
))
def test_bulk_copy_interrupted_rows_close_the_connection(copy_conn, copy_table, batch_size,
                                                         last, error):
    """Later queries got the results of the queries before them."""
    with pytest.raises(error):
        copy_conn.bulk_copy(copy_table, _failing_rows(last), batch_size=batch_size)
    for _ in range(3):
        with pytest.raises(pymssql.InterfaceError, match="Connection is closed"):
            _rows(copy_conn, "SELECT 1")

    # The connection of the fixture is closed.
    with pymssqlconn() as conn:
        copied = _rows(conn, f"SELECT COUNT(*) FROM {copy_table}")[0][0]
    # Finished batches stay, as autocommit is on. A batch is finished when the next row
    # arrives, which does not happen if the iterator fails.
    given = 2 if last is None else 3
    assert copied == (given - 1) // batch_size * batch_size


@pytest.mark.mssql_server_required
def test_bulk_copy_interrupted_rows_roll_back(copy_table):
    # Not copy_conn, which has autocommit on.
    with pymssqlconn() as conn:
        conn.cursor().execute(f"INSERT {copy_table} VALUES (1, 'x')")
        with pytest.raises(RuntimeError):
            conn.bulk_copy(copy_table, _failing_rows(None), batch_size=1)
        with pytest.raises(pymssql.InterfaceError, match="Connection is closed"):
            conn.rollback()
        conn.close()
    with pymssqlconn() as conn:
        assert _rows(conn, f"SELECT COUNT(*) FROM {copy_table}") == [(0,)]


@pytest.mark.mssql_server_required
def test_bulk_copy_rejected_batch_keeps_the_connection(copy_conn):
    copy_conn.cursor().execute("CREATE TABLE #t (a INT PRIMARY KEY)")
    with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
        copy_conn.bulk_copy("#t", [(1,), (2,), (2,), (2,), (3,)], batch_size=2)
    assert excinfo.value.number == 2627
    assert _rows(copy_conn, "SELECT a FROM #t ORDER BY a") == [(1,), (2,)]
    copy_conn.bulk_copy("#t", [(3,)])
    assert _rows(copy_conn, "SELECT a FROM #t ORDER BY a") == [(1,), (2,), (3,)]


@pytest.mark.mssql_server_required
def test_bulk_copy_rejected_by_the_server_keeps_the_connection():
    name = f"bulk_{uuid.uuid4().hex[:8]}"
    with pymssqlconn() as conn:
        # Without a commit, the table and the user are gone when the connection closes.
        cursor = conn.cursor()
        cursor.execute(f"CREATE TABLE {name} (a INT)")
        cursor.execute(f"CREATE USER {name}_user WITHOUT LOGIN")
        cursor.execute(f"GRANT SELECT ON {name} TO {name}_user")
        cursor.execute(f"EXECUTE AS USER = '{name}_user'")
        with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
            conn.bulk_copy(name, [(2,)])
        assert excinfo.value.number == 229
        assert _rows(conn, "SELECT 5, @@TRANCOUNT") == [(5, 1)]


@pytest.mark.mssql_server_required
def test_bulk_copy_connection_closed_by_the_iterator(copy_conn):
    copy_conn.cursor().execute("CREATE TABLE #t (a INT)")

    def rows():
        yield (1,)
        copy_conn.close()
        yield (2,)

    with pytest.raises(_mssql.MSSQLDriverException, match="Not connected"):
        copy_conn.bulk_copy("#t", rows())


@pytest.mark.mssql_server_required
def test_bulk_copy_from_a_cursor_of_the_same_connection(copy_conn):
    copy_conn.cursor().execute("CREATE TABLE #t (a INT)")
    cursor = copy_conn.cursor()
    cursor.execute("SELECT 1 UNION ALL SELECT 2")
    with pytest.raises(pymssql.InterfaceError, match="in use by bulk_copy"):
        copy_conn.bulk_copy("#t", cursor)
    # Nothing has been sent.
    assert _rows(copy_conn, "SELECT COUNT(*) FROM #t") == [(0,)]


@pytest.mark.mssql_server_required
def test_bulk_copy_from_a_cursor_of_another_connection(copy_conn):
    copy_conn.cursor().execute("CREATE TABLE #t (a INT)")
    # The rows must come from a second connection.
    with pymssqlconn() as source:
        cursor = source.cursor()
        cursor.execute("SELECT 1 UNION ALL SELECT 2")
        copy_conn.bulk_copy("#t", cursor)
    assert _rows(copy_conn, "SELECT a FROM #t ORDER BY a") == [(1,), (2,)]


@pytest.mark.mssql_server_required
@pytest.mark.parametrize("prefix", ("#", ""))
def test_bulk_copy_beside_an_uncommitted_new_table(prefix):
    """Before TDS 7.3 the column lookup waited for new tables of other sessions."""
    table, other_table = (f"{prefix}bulk_{uuid.uuid4().hex[:8]}" for _ in range(2))
    # Two sessions with open transactions. Without a commit, the tables are gone when
    # the connections close.
    with pymssqlconn() as other, pymssqlconn(tds_version="7.2") as conn:
        other.cursor().execute(f"CREATE TABLE {other_table} (a INT)")
        cursor = conn.cursor()
        cursor.execute(f"CREATE TABLE {table} (a INT, d DATETIME2(3))")
        cursor.execute("SET LOCK_TIMEOUT 5000")
        value = datetime.datetime(2024, 6, 15, 10, 20, 30, 123000)
        conn.bulk_copy(table, [(1, value)])
        assert _rows(conn, f"SELECT a, CONVERT(VARCHAR(30), d, 126) FROM {table}") == [
            (1, "2024-06-15T10:20:30.123")]


@pytest.mark.mssql_server_required
def test_bulk_copy_rows_that_are_dictionaries(copy_conn):
    copy_conn.cursor().execute("CREATE TABLE #t (a VARCHAR(10))")
    with pytest.raises(TypeError, match="not a dictionary"):
        copy_conn.bulk_copy("#t", [{"a": "x"}])
    assert _rows(copy_conn, "SELECT a FROM #t") == []


@pytest.mark.mssql_server_required
def test_bulk_copy_value_larger_than_2_gb(copy_conn):
    copy_conn.cursor().execute("CREATE TABLE #t (a VARBINARY(MAX))")
    with pytest.raises(_mssql.MSSQLDriverException, match="larger than 2 GB"):
        copy_conn.bulk_copy("#t", [(bytes(2 ** 31),)])


@pytest.mark.slow
@pytest.mark.mssql_server_required
def test_bulk_copy_lets_other_threads_run(copy_conn):
    name = f"bulk_{uuid.uuid4().hex[:8]}"
    copy_conn.cursor().execute(f"CREATE TABLE {name} (a VARCHAR(8000))")
    locked = threading.Event()

    def hold_lock():
        with pymssqlconn(autocommit=True) as conn:
            cursor = conn.cursor()
            cursor.execute(f"BEGIN TRAN; SELECT * FROM {name} WITH (TABLOCKX, HOLDLOCK)")
            cursor.fetchall()
            locked.set()
            # The server ends the wait, so a copy that blocks all threads ends too.
            cursor.execute("WAITFOR DELAY '00:00:02'; COMMIT")

    def copy():
        copy_conn.bulk_copy(name, [("x" * 8000,)] * 4000, batch_size=None)

    threads = [threading.Thread(target=hold_lock), threading.Thread(target=copy)]
    threads[0].start()
    try:
        assert locked.wait(10)
        threads[1].start()
        longest = 0
        last = time.monotonic()
        while threads[1].is_alive():
            time.sleep(0.01)
            now = time.monotonic()
            longest = max(longest, now - last)
            last = now
    finally:
        for thread in threads:
            if thread.ident is not None:
                thread.join()
        with pymssqlconn(autocommit=True) as conn:
            conn.cursor().execute(f"DROP TABLE {name}")
    assert longest < 1
