# -*- coding: utf-8 -*-
"""
Test charset usage in queries.
"""

import unittest

import pytest

from .helpers import drop_table, pymssqlconn


@pytest.mark.mssql_server_required
class TestCharset(unittest.TestCase):

    def setUp(self):
        self.conn = pymssqlconn(charset='WINDOWS-1251')

    def test_charset(self):
        cursor = self.conn.cursor()

        try:
            cursor.execute(
                'select %s, %s',
                ('Здравствуй', 'Мир')  # Russian strings
            )
        except UnicodeDecodeError as e:
            self.fail("cursor.execute() raised %s unexpectedly: %s" % (e.__class__.__name__, e))

        a, b = cursor.fetchone()

        self.assertEqual(a, 'Здравствуй')
        self.assertEqual(b, 'Мир')


@pytest.mark.mssql_server_required
class TestLimitedCharset(unittest.TestCase):
    """
    Data not representable in the character set passed to connect()
    """
    tablename = 'test_limited_charset'
    names = ['Gord', 'Renée', 'Привет', '\U0001F600']

    def setUp(self):
        self.conn = pymssqlconn(charset='ISO-8859-1')
        drop_table(self.conn._conn, self.tablename)
        self.conn._conn.execute_non_query(
            f'CREATE TABLE {self.tablename} (id int not null, name nvarchar(50) not null)')

    def tearDown(self):
        drop_table(self.conn._conn, self.tablename)
        self.conn.close()

    def fetch_names(self):
        # use UTF-8 to be able to read any data
        with pymssqlconn() as conn:
            cursor = conn.cursor()
            cursor.execute(f'SELECT name FROM {self.tablename} ORDER BY id')
            return [row[0] for row in cursor.fetchall()]

    def test_charset_attribute(self):
        # UTF-8 is used if FreeTDS is able to convert data
        self.assertIn(self.conn._conn.charset, ('ISO-8859-1', 'UTF-8'))

    def test_bulk_copy(self):
        self.conn.bulk_copy(self.tablename, list(enumerate(self.names)))
        self.conn.commit()
        self.assertEqual(self.fetch_names(), self.names)

    def test_bytes_query(self):
        query = f"INSERT INTO {self.tablename} VALUES (1, N'Renée')".encode('ISO-8859-1')
        self.conn._conn.execute_non_query(query)
        self.conn.commit()
        self.assertEqual(self.fetch_names(), ['Renée'])

    def test_bytes_executemany(self):
        query = f"INSERT INTO {self.tablename} VALUES (%d, N'é' + %s)".encode('ISO-8859-1')
        cursor = self.conn.cursor()
        cursor.executemany(query, [(1, 'à'), (2, 'b')], batch_size=10)
        self.conn.commit()
        self.assertEqual(self.fetch_names(), ['éà', 'éb'])
