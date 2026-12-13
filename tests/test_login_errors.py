# -*- coding: utf-8 -*-
"""
Error reporting for connections that fail before a DBPROCESS exists.

Errors raised during dbopen() have no connection object to go to, so pymssql
keeps them in "no-connection" error state. These tests check that each failed
connect reports its own error, both one after another and concurrently.
"""

import re
import socket
import threading

import pytest

from pymssql import _mssql

from .helpers import config


def _closed_port():
    """Return a local TCP port with nothing listening on it."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class _DroppingServer:
    """Accepts connections, reads the prelogin packet and hangs up."""

    def __init__(self):
        self._socket = socket.socket()
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(64)
        self.port = self._socket.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._socket.close()
        self._thread.join(timeout=1)

    def _serve(self):
        while True:
            try:
                client, _ = self._socket.accept()
            except OSError:
                return
            try:
                client.settimeout(5)
                client.recv(8192)
            except OSError:
                pass
            finally:
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                client.close()


def _dblib_errors(text):
    """Return the set of DB-Library message numbers in an error text."""
    return {int(n) for n in re.findall(rb"DB-Lib error message (\d+)", text)}


def _failed_connect(**kwargs):
    with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
        _mssql.connect(**kwargs)
    return excinfo.value


@pytest.mark.mssql_server_required
def test_consecutive_failed_connects_report_their_own_error():
    """A lower-severity failure after a higher-severity one reports its own error."""
    login_failed = _failed_connect(
        server=config.server, port=config.port, user=config.user,
        password=(config.password or "") + "-wrong")
    assert login_failed.number == 18456
    assert login_failed.severity > 9

    refused = _failed_connect(
        server="127.0.0.1", port=str(_closed_port()), user="sa", password="x")
    assert _dblib_errors(refused.text) == {20009}
    assert refused.number == 20009
    assert refused.severity == 9


@pytest.mark.timeout(120)
def test_concurrent_failed_connects_report_their_own_error():
    """Concurrent failed connects do not mix up their error text.

    Half of the threads connect to a closed port, half to a server that hangs
    up after the prelogin. Finding 4 in the research is an inference from the
    code; if this cannot fail before the fix it stays as a regression test.

    The two cases are told apart by DB-Library message number, not by the
    operating system's text: a refused connect reports only 20009 ("Unable to
    connect") on every platform. A dropped one never reports 20009, but its
    other messages differ: Linux reports "Unexpected EOF" (20017), macOS may
    report "Connection reset by peer" (20004) and Windows only 20002.
    """
    num_threads = 16
    iterations = 10
    problems = []
    refused_port = str(_closed_port())

    with _DroppingServer() as dropper:
        dropper_port = str(dropper.port)

        def connect_and_fail(thread_id):
            refuse = thread_id % 2 == 0
            port = refused_port if refuse else dropper_port
            for _ in range(iterations):
                try:
                    _mssql.connect(server="127.0.0.1", port=port, user="sa",
                                   password="x")
                except _mssql.MSSQLDatabaseException as exc:
                    errors = _dblib_errors(exc.text)
                    if refuse:
                        ok = errors == {20009}
                    else:
                        ok = bool(errors) and 20009 not in errors
                    if not ok:
                        problems.append((thread_id, exc.text))
                except Exception as exc:
                    problems.append((thread_id, repr(exc)))
                else:
                    problems.append((thread_id, "connected unexpectedly"))

        threads = [threading.Thread(target=connect_and_fail, args=(i,))
                   for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=90)

    assert not any(thread.is_alive() for thread in threads)
    assert problems == []
