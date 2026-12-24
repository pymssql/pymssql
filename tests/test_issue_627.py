"""The packet size can be set, which raises the limit of the query size.

Issue: https://github.com/pymssql/pymssql/issues/627
"""

import pytest

from .helpers import pymssqlconn

pytestmark = pytest.mark.mssql_server_required


def _packet_size(connection):
    cursor = connection.cursor()
    cursor.execute("SELECT net_packet_size FROM sys.dm_exec_connections "
                   "WHERE session_id = @@SPID")
    return cursor.fetchone()[0]


def test_packet_size():
    # The server may lower the size, so don't compare with exact values.
    with pymssqlconn(packet_size=4096) as small, pymssqlconn(packet_size=16384) as large:
        assert _packet_size(large) > _packet_size(small)
        assert large._conn.max_query_size > small._conn.max_query_size


@pytest.mark.parametrize("value", [-1, 0, 512, 4095, 32768])
def test_packet_size_out_of_range(value):
    with pytest.raises(ValueError, match="packet_size"):
        pymssqlconn(packet_size=value)


@pytest.mark.parametrize("value", ["8192", 8192.0])
def test_packet_size_wrong_type(value):
    with pytest.raises(TypeError, match="integer"):
        pymssqlconn(packet_size=value)


@pytest.mark.slow
def test_large_string_needs_large_packets():
    """A query over 65535 packets is rejected by the server (#805)."""
    length = 140_000_000
    with pymssqlconn(packet_size=32767) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT DATALENGTH(%s)", ("a" * length,))
        assert cursor.fetchone()[0] == 2 * length
