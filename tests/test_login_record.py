# -*- coding: utf-8 -*-
"""
The login record is freed when MSSQLConnection() raises before dbopen().

The record is C memory that tracemalloc does not see, so the tests watch the
resident set size of the process instead. A leaked record is about 450 bytes.

The size can also grow by a few MiB for other reasons, but not again and again as
with a leak. So the tests fail only if it grows in every round.
"""

import pytest

from pymssql import _mssql

from .helpers import closed_local_port, rss_kib

ATTEMPTS = 20000
ROUNDS = 4

# No charset can encode it. If FreeTDS supports DBSETLCHARCONV the user name and
# password are encoded in UTF-8 whatever the charset is.
LONE_SURROGATE = "\ud800"


@pytest.mark.parametrize("kwargs, error", [
    ({"charset": "no-such-codec", "user": "u"}, LookupError),
    ({"charset": "ascii", "user": LONE_SURROGATE}, UnicodeEncodeError),
    ({"charset": "ascii", "password": LONE_SURROGATE}, UnicodeEncodeError),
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
    growth = []
    for _ in range(ROUNDS):
        before = rss_kib()
        fail(ATTEMPTS)
        growth.append(rss_kib() - before)
        # Leaked records would add about 8.5 MiB in each round.
        if growth[-1] < 2048:
            return
    pytest.fail(f"the process grew in every round, by {growth} KiB")
