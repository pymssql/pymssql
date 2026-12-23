# -*- coding: utf-8 -*-
"""
DB-Library errors, as the error handler records them.

That a failed connect reports its own error is tested in test_login_errors.py.
"""

import pytest

from pymssql import _mssql

from .helpers import closed_local_port


def _refused_connect():
    return _mssql.connect(server="127.0.0.1", port=str(closed_local_port()),
                          user="sa", password="x")


def test_errors_below_min_error_severity_are_ignored(monkeypatch):
    monkeypatch.setattr(_mssql, "min_error_severity", 10)
    with pytest.raises(_mssql.MSSQLDriverException, match="unknown reason"):
        _refused_connect()
