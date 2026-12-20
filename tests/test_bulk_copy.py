# -*- coding: utf-8 -*-
"""
Test bulk copy.
"""

import unittest
import datetime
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

    def test_missing_table(self, conn):
        with pytest.raises(_mssql.MSSQLDatabaseException, match="Invalid object name"):
            conn.bulk_copy("no_such_table", self.rows)
