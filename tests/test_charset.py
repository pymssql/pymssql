# -*- coding: utf-8 -*-
"""
Test charset usage in queries.
"""

import unittest

import pytest

from pymssql import _mssql

from .helpers import closed_local_port, drop_table, pymssqlconn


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


@pytest.mark.parametrize("length", [100, 150])
def test_too_long_charset_name(length):
    """A name that does not fit the 100-byte buffer of the connection is refused.

    It used to be copied without its terminating NUL, and FreeTDS read past the
    end of the buffer.
    """
    with pytest.raises(ValueError, match="'charset' must be shorter than 100 bytes"):
        _mssql.connect(server="127.0.0.1", port=str(closed_local_port()),
                       charset="x" * length)


def test_longest_charset_name():
    """A 99-byte name passes the length check; the connect fails later.

    No such character set exists, so the connect still fails, but not with
    ValueError. If FreeTDS supports DBSETLCHARCONV the name is looked up before
    connecting, which raises LookupError. No user name or password is given, as
    they would be encoded in the charset first.
    """
    with pytest.raises((LookupError, _mssql.MSSQLDatabaseException,
                        _mssql.MSSQLDriverException)):
        _mssql.connect(server="127.0.0.1", port=str(closed_local_port()),
                       charset="x" * 99)
