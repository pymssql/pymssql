"""varchar columns in Hebrew and Chinese code pages are decoded correctly.

Issues:

- https://github.com/pymssql/pymssql/issues/742 -- Hebrew
- https://github.com/pymssql/pymssql/issues/820 -- Chinese, with charset="GBK"
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


def test_hebrew_varchar_column():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("CREATE TABLE #t (name varchar(40) COLLATE Hebrew_CI_AS)")
        cursor.execute("INSERT INTO #t VALUES (N'חגית')")
        cursor.execute("SELECT name FROM #t")

        assert cursor.fetchall() == [("חגית",)]


def test_chinese_varchar_column_with_gbk_charset():
    with pymssqlconn(charset="GBK") as conn:
        cursor = conn.cursor()
        cursor.execute("CREATE TABLE #t (name varchar(40) COLLATE Chinese_PRC_CI_AS)")
        cursor.execute("INSERT INTO #t VALUES (N'信息部'), (N'执行人')")
        cursor.execute("SELECT name FROM #t WHERE name LIKE N'%信息部%'")

        assert cursor.fetchall() == [("信息部",)]
