"""read_only=True connects with ApplicationIntent=ReadOnly.

Issues:

- https://github.com/pymssql/pymssql/issues/852
- https://github.com/pymssql/pymssql/issues/885
"""

import pymssql
import pytest

from .test_connection_timeout import _TdsStub


@pytest.mark.parametrize("read_only", [False, True])
def test_read_only_intent(read_only):
    with _TdsStub() as server:
        pymssql.connect(server="127.0.0.1", port=server.port, user="sa",
                        password="test", read_only=read_only, autocommit=True,
                        timeout=5).close()

    type_flags = server.login[26]  # TypeFlags of the LOGIN7 packet
    assert bool(type_flags & 0x20) == read_only  # fReadOnlyIntent
