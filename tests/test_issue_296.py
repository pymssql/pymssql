"""autocommit(True) and rollback() work after the server rolled the transaction back.

Issue: https://github.com/pymssql/pymssql/issues/296
"""

import pymssql
import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

UNCOMMITTABLE = """
    SET XACT_ABORT ON
    BEGIN TRY SELECT CONVERT(int, 'x') END TRY
    BEGIN CATCH SELECT 1 END CATCH
"""


def trancount(cursor):
    cursor.execute("SELECT @@TRANCOUNT")
    return cursor.fetchone()[0]


def test_autocommit_after_server_rollback():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        with pytest.raises(pymssql.OperationalError):
            cursor.execute("SELECT CONVERT(int, 'x')")  # rolls back
        conn.autocommit(True)

        assert conn.autocommit_state is True
        assert trancount(cursor) == 0


def test_autocommit_after_uncommittable_transaction():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute(UNCOMMITTABLE)
        conn.autocommit(True)

        assert trancount(cursor) == 0


def test_autocommit_rolls_back_open_transaction():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("CREATE TABLE #t (a int)")
        conn.autocommit(True)

        cursor.execute("SELECT OBJECT_ID('tempdb..#t')")
        assert cursor.fetchone()[0] is None


def test_rollback_after_server_rollback_in_german():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("SET LANGUAGE German")
        with pytest.raises(pymssql.OperationalError):
            cursor.execute("SELECT CONVERT(int, 'x')")  # rolls back
        conn.rollback()

        assert trancount(cursor) == 1


def test_rollback_after_uncommittable_transaction():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute(UNCOMMITTABLE)
        conn.rollback()

        assert trancount(cursor) == 1
