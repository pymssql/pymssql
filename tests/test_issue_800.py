"""Rows selected by a stored procedure are available after callproc().

Issue: https://github.com/pymssql/pymssql/issues/800
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


def test_result_sets_after_callproc():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("CREATE PROCEDURE #p AS SELECT 'first'; SELECT 'second'")
        cursor.callproc("#p")

        assert cursor.fetchall() == [("first",)]
        assert cursor.nextset()
        assert cursor.fetchall() == [("second",)]
        assert cursor.nextset() is None
