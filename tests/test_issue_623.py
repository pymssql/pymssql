"""Float values are not rounded to two decimals.

Issue: https://github.com/pymssql/pymssql/issues/623
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def cursor():
    connection = pymssqlconn(autocommit=True)
    yield connection.cursor()
    connection.close()


def test_float_is_not_rounded(cursor):
    cursor.execute("SELECT CAST(0.0156 AS float), CAST(0.586 AS float)")

    assert cursor.fetchone() == (0.0156, 0.586)


def test_real_is_not_rounded(cursor):
    cursor.execute("SELECT CAST(0.0156 AS real), CAST(0.586 AS real)")

    # real keeps about 7 digits.
    assert cursor.fetchone() == pytest.approx((0.0156, 0.586), rel=1e-6)
