"""commit() recovers after the server rolled the transaction back.

Issue: https://github.com/pymssql/pymssql/issues/747
"""

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


def test_commit_after_server_rollback():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        with pytest.raises(pymssql.OperationalError):
            cursor.execute("SELECT CONVERT(int, 'Testing')")  # rolls back
        with pytest.raises(pymssql.OperationalError, match="Cannot commit"):
            conn.commit()

        conn.commit()


def test_failed_commit_keeps_open_transaction():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1; SELECT 1/0")  # the error is not read yet
        with pytest.raises(pymssql.OperationalError, match="Cannot commit"):
            conn.commit()

        cursor.execute("SELECT @@TRANCOUNT")
        assert cursor.fetchone()[0] == 1
