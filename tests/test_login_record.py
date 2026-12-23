# -*- coding: utf-8 -*-
"""
The login record is freed when MSSQLConnection() raises before dbopen().

The record is C memory that tracemalloc does not see, so the tests watch the
resident set size of the process instead. A leaked record is about 450 bytes.
"""

import os
import sys

import pytest

from pymssql import _mssql

from .helpers import closed_local_port

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="reads /proc/self/statm")

ATTEMPTS = 20000


def _rss_kib():
    with open("/proc/self/statm") as statm:
        pages = int(statm.read().split()[1])
    return pages * os.sysconf("SC_PAGE_SIZE") // 1024


@pytest.mark.parametrize("kwargs, error", [
    ({"charset": "no-such-codec", "user": "u"}, LookupError),
    ({"charset": "ascii", "user": "§"}, UnicodeEncodeError),
    ({"charset": "ascii", "password": "§"}, UnicodeEncodeError),
    ({"tds_version": "9.9"}, _mssql.MSSQLException),
], ids=["unknown-charset", "user-not-in-charset", "password-not-in-charset",
        "unknown-tds-version"])
def test_login_record_freed_on_error(kwargs, error):
    port = str(closed_local_port())

    def fail(attempts):
        for _ in range(attempts):
            with pytest.raises(error):
                _mssql.connect(server="127.0.0.1", port=port, **kwargs)

    fail(1000)  # let the allocator settle
    before = _rss_kib()
    fail(ATTEMPTS)
    # Leaked records would add about 8.5 MiB.
    assert _rss_kib() - before < 2048
