"""IPv6 addresses can be used as the server name.

Issue: https://github.com/pymssql/pymssql/issues/642
"""

import pytest

from pymssql import _mssql


@pytest.mark.parametrize("server, expected", [
    ("host", "host:1433"),
    ("host:5000", "host:5000"),
    ("host,5000", "host:5000"),
    ("::1", "[::1]:1433"),
    ("[::1]", "[::1]:1433"),
    ("[::1]:5000", "[::1]:5000"),
    ("[::1],5000", "[::1]:5000"),
])
def test_add_port(server, expected):
    assert _mssql._add_port(server, "1433") == expected
