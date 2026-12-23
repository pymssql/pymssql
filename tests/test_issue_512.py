"""Rejected logins do not leak memory.

Issue: https://github.com/pymssql/pymssql/issues/512

The leak is in C memory, so the test watches the resident set size, as
test_login_record.py does. The server rejects each login and writes a failed
login (error 18456) to its error log: a run adds about 2200 entries there.
"""

import gc

import pymssql
import pytest

from .helpers import config, rss_kib

pytestmark = pytest.mark.mssql_server_required

ATTEMPTS = 2000


def _failed_logins(count):
    for _ in range(count):
        with pytest.raises(pymssql.OperationalError):
            pymssql.connect(server=config.server, port=config.port,
                            user="pymssql_no_such_login", password="wrong")


@pytest.mark.slow
def test_rejected_logins_do_not_leak():
    rss_kib()  # skip before any login if the memory size cannot be read
    _failed_logins(200)  # let the allocator settle
    gc.collect()
    before = rss_kib()
    _failed_logins(ATTEMPTS)
    gc.collect()

    # A leak as small as a login record (about 450 bytes) would add about
    # 880 KiB; allocator noise stays under 100 KiB.
    assert rss_kib() - before < 512
