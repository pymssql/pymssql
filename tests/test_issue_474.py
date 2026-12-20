"""callproc() passes non-ASCII strings to nvarchar parameters.

Issue: https://github.com/pymssql/pymssql/issues/474
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    connection = pymssqlconn(autocommit=True)
    yield connection
    connection.close()


def test_callproc_cjk_string(conn):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #echo @name nvarchar(60) = N'' AS SELECT @name")
    cursor.callproc("#echo", ("测试",))

    assert cursor.fetchall() == [("测试",)]
