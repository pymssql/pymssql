"""Time zone aware datetimes of named zones are sent with their UTC offset.

Issue: https://github.com/pymssql/pymssql/issues/889
"""

import datetime

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required

# Like pendulum's zones, the name does not say what the offset is.
VALUE = datetime.datetime(2024, 3, 29, 1, 2, 3, 123145, tzinfo=datetime.timezone(
    datetime.timedelta(hours=-5), "America/Chicago"))


def test_named_zone_as_datetimeoffset():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT CAST(%s AS datetimeoffset)", (VALUE,))
        result = cursor.fetchone()[0]

        assert result == VALUE
        assert result.utcoffset() == VALUE.utcoffset()


def test_named_zone_compared_with_current_time():
    in_an_hour = datetime.datetime.now(VALUE.tzinfo) + datetime.timedelta(hours=1)
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT CASE WHEN %s > SYSDATETIMEOFFSET() THEN 1 ELSE 0 END", (in_an_hour,))

        assert cursor.fetchone()[0] == 1
