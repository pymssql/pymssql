"""
Test maximum query size.
"""

import logging
import time

import pytest

import pymssql
from .helpers import pymssqlconn

log = logging.getLogger(__name__)

pytestmark = pytest.mark.mssql_server_required

# SQL Server accepts at most 65535 packets per batch; each packet has an
# 8-byte header and the batch starts with a 22-byte ALL_HEADERS block (TDS 7.2
# and later), so with UCS-2 the limit is (65535 * (P - 8) - 22) // 2 characters.
PREFIX = "SELECT 1 /*"
SUFFIX = "*/"


@pytest.fixture
def conn():
    connection = pymssqlconn()
    yield connection
    connection.close()


def _padded_query(length):
    """Return a query of exactly *length* characters that selects 1."""
    return PREFIX + "A" * (length - len(PREFIX) - len(SUFFIX)) + SUFFIX


def _run(connection, query):
    started = time.monotonic()
    cursor = connection.cursor()
    try:
        cursor.execute(query)
        return cursor.fetchone()
    finally:
        log.debug("query of %d characters took %.2f s", len(query),
                  time.monotonic() - started)


@pytest.mark.timeout(120)
def test_max_query_size_matches_packet_size(conn):
    cursor = conn.cursor()
    cursor.execute("SELECT net_packet_size FROM sys.dm_exec_connections "
                   "WHERE session_id = @@SPID")
    packet_size = cursor.fetchone()[0]
    log.debug("packet size %d, tds_version %s, max_query_size %d",
              packet_size, conn._conn.tds_version, conn._conn.max_query_size)
    assert conn._conn.max_query_size == (65535 * (packet_size - 8) - 22) // 2


@pytest.mark.timeout(120)
def test_batch_at_the_limit(conn):
    limit = conn._conn.max_query_size
    tds_version = conn._conn.tds_version
    # TDS 7.0/7.1 send no ALL_HEADERS, so their limit is 11 characters higher.
    over = limit + 1 if tds_version >= 7.2 else limit + 12
    log.debug("tds_version %s, limit %d, over %d", tds_version, limit, over)

    assert _run(conn, _padded_query(limit)) == (1,)

    over_conn = pymssqlconn()
    try:
        with pytest.raises(pymssql.OperationalError):
            _run(over_conn, _padded_query(over))
    finally:
        try:
            over_conn.close()
        except pymssql.Error:
            # The server drops the connection after a batch over the limit.
            pass


@pytest.mark.timeout(120)
def test_max_query_size_override(conn):
    conn._conn.max_query_size = 1000
    assert conn._conn.max_query_size == 1000
