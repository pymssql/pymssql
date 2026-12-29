# -*- coding: utf-8 -*-
"""
Test queries.
"""

import pytest

from .helpers import pymssqlconn, drop_table


@pytest.mark.mssql_server_required
class Test_609:

    table_name = 'testtab'
    table_ddl = f'''
        CREATE TABLE {table_name} (
            int_col int,
            int_col_none int,
            text_col nvarchar(100)
            )
    '''
    N = 10
    table_data = tuple( (x, f"Column {x}") for x in range(N) )

    @classmethod
    def setup_class(cls):
        cls.conn = pymssqlconn(encryption='require')
        drop_table(cls.conn._conn, cls.table_name)
        cls.create_test_table()
        cls.fill_test_table()

    @classmethod
    def teardown_class(cls):
        drop_table(cls.conn._conn, cls.table_name)
        cls.conn.close()

    @classmethod
    def create_test_table(cls):
        with cls.conn.cursor() as c:
            c.execute(cls.table_ddl)

    @classmethod
    def fill_test_table(cls):
        query = f"INSERT INTO {cls.table_name} (int_col, text_col) VALUES (%d, %s);"
        with cls.conn.cursor() as c:
            for vals in cls.table_data:
                c.execute(query, vals)


    def test_text0(self):
        with self.conn.cursor() as c:
            c.execute(f'SELECT * FROM {self.table_name} WHERE text_col=%s', "a")
            rows = c.fetchall()
            assert len(rows) == 0


    @pytest.mark.parametrize('i', range(N))
    def test_int(self, i):
        int_col, text_col = self.table_data[i]
        with self.conn.cursor() as c:
            c.execute(f'SELECT * FROM {self.table_name} WHERE int_col=%s', (int_col, ))
            rows = c.fetchall()
            assert len(rows) == 1
            assert rows[0] == (int_col, None, text_col)


    @pytest.mark.parametrize('i', range(N))
    def test_int_pymssql(self, i):
        int_col, text_col = self.table_data[i]
        with self.conn.cursor() as c:
            c.execute(f'SELECT * FROM {self.table_name} WHERE int_col=%s', int_col)
            rows = c.fetchall()
            assert len(rows) == 1
            assert rows[0] == (int_col, None, text_col)


    @pytest.mark.parametrize('i', range(N))
    def test_text(self, i):
        int_col, text_col = self.table_data[i]
        with self.conn.cursor() as c:
            c.execute(f'SELECT * FROM {self.table_name} WHERE text_col=%s', (text_col, ))
            rows = c.fetchall()
            assert len(rows) == 1
            assert rows[0] == (int_col, None, text_col)


    @pytest.mark.parametrize('i', range(N))
    def test_text_pymssql(self, i):
        int_col, text_col = self.table_data[i]
        with self.conn.cursor() as c:
            c.execute(f'SELECT * FROM {self.table_name} WHERE text_col=%s', text_col)
            rows = c.fetchall()
            assert len(rows) == 1
            assert rows[0] == (int_col, None, text_col)


@pytest.fixture
def cursor():
    connection = pymssqlconn(autocommit=True)
    yield connection.cursor()
    connection.close()


@pytest.mark.mssql_server_required
def test_queries_in_turns_on_one_connection(cursor):
    """The connection keeps the last query split; other queries and values replace it."""
    queries = [
        ("SELECT %s, %s", (1, "a'b"), (1, "a'b")),
        ("SELECT %s, %s", ("%s", None), ("%s", None)),
        ("SELECT %s, %s", (-1, -2), (-1, -2)),
        ("SELECT 5-%s, %s", (-1, 2), (6, 2)),
        ("SELECT '%%s', %s", (3,), ("%%s", 3)),
        ("SELECT %s /* it's */, %s -- end", (4, 5), (4, 5)),
        ("SELECT %(a)s, %(b)s", {"a": 6, "b": 7}, (6, 7)),
        ("SELECT %s, %s" + " " * 70000, (8, 9), (8, 9)),
    ]
    for _ in range(3):
        for query, params, expected in queries:
            for _ in range(2):
                cursor.execute(query, params)
                assert cursor.fetchone() == expected


@pytest.mark.mssql_server_required
def test_errors_repeat_for_the_same_query(cursor):
    """A query that was split before still gets its parameters checked."""
    for _ in range(3):
        cursor.execute("SELECT %s, %s", (1, 2))
        assert cursor.fetchone() == (1, 2)
        with pytest.raises(ValueError, match="more placeholders in sql than params"):
            cursor.execute("SELECT %s, %s", (1,))
        with pytest.raises(ValueError, match="inside a string literal"):
            cursor.execute("SELECT '%s', %s", (1, 2))
