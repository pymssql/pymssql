"""The appname parameter sets the application name seen by the server.

Issue: https://github.com/pymssql/pymssql/issues/486
"""

import pytest

from pymssql import _mssql

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.mark.parametrize("appname", ["my application", "приложение"])
def test_appname(appname):
    # appname is a login parameter, so each test opens its own connection.
    with pymssqlconn(appname=appname) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT APP_NAME()")
        assert cursor.fetchone()[0] == appname


def test_default_appname():
    with pymssqlconn() as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT APP_NAME()")
        assert cursor.fetchone()[0] == f"pymssql={_mssql.__full_version__}"
