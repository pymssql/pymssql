"""The type codes in cursor.description match the DB-API type objects.

Issue: https://github.com/pymssql/pymssql/issues/830
"""

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


def test_type_codes():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 'a', 0x01, 1, GETDATE(), CAST(1 AS decimal(5, 2))")

        assert [column[1] for column in cursor.description] == [
            pymssql.STRING, pymssql.BINARY, pymssql.NUMBER, pymssql.DATETIME,
            pymssql.DECIMAL]
