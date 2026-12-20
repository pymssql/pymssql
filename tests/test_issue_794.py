"""A geometry value read as bytes can be inserted again.

Issue: https://github.com/pymssql/pymssql/issues/794
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


def test_copy_geometry():
    with pymssqlconn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT geometry::STGeomFromText('LINESTRING (1 2, 3 4)', 0)")
        value = cursor.fetchone()[0]
        assert isinstance(value, bytes)

        cursor.execute("CREATE TABLE #t (g geometry)")
        cursor.execute("INSERT INTO #t VALUES (%s)", (value,))
        cursor.execute("SELECT g.STAsText() FROM #t")

        assert cursor.fetchone()[0] == "LINESTRING (1 2, 3 4)"
