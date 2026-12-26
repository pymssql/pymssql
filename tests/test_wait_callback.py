"""Tests for set_wait_callback() that do not need gevent."""

import pytest

from pymssql import _mssql

from .helpers import mssqlconn


class ClearedWhileChecked:
    """A wait callback that is removed while pymssql checks whether one is set.

    This is what another thread calling set_wait_callback(None) can do.
    """

    def __init__(self):
        self.filenos = []

    def __bool__(self):
        _mssql.set_wait_callback(None)
        return True

    def __call__(self, read_fileno):
        self.filenos.append(read_fileno)


@pytest.fixture
def restore_wait_callback():
    """Remove the wait callback after the test: it is process-wide."""
    yield
    _mssql.set_wait_callback(None)


@pytest.mark.mssql_server_required
def test_callback_cleared_while_it_is_checked(restore_wait_callback):
    callback = ClearedWhileChecked()
    with mssqlconn() as conn:
        _mssql.set_wait_callback(callback)
        assert conn.execute_scalar('SELECT 1') == 1
    assert len(callback.filenos) == 1
