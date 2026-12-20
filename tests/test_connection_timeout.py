# -*- coding: utf-8 -*-

import logging
import socket
import struct
import threading
import time

import pytest
import pymssql
from pymssql import _mssql

log = logging.getLogger(__name__)


@pytest.fixture(autouse=True)
def _restore_login_timeout():
    """Restore the process-wide login timeout after each test.

    pymssql.connect() sets _mssql.login_timeout on every call; without this a
    test's value would apply to later _mssql.connect() calls in the process.
    """
    saved = _mssql.login_timeout
    yield
    _mssql.login_timeout = saved


def _tds_packet(body):
    return struct.pack(">BBHHBB", 0x04, 0x01, len(body) + 8, 0, 1, 0) + body


def _prelogin_response():
    options = [(0x00, b"\x0f\x00\x0b\xb8\x00\x00"), (0x01, b"\x02")]
    header, data = b"", b""
    offset = 5 * len(options) + 1
    for token, payload in options:
        header += struct.pack(">BHH", token, offset, len(payload))
        offset += len(payload)
        data += payload
    return _tds_packet(header + b"\xff" + data)


def _login_response(tds_version):
    name = "tds-stub".encode("utf-16-le")
    login_ack = (
        b"\x01" + tds_version[::-1] + bytes([len(name) // 2]) + name
        + b"\x10\x00\x00\x00"
    )
    env = "4096".encode("utf-16-le")
    env_change = (
        b"\x04" + bytes([len(env) // 2]) + env
        + bytes([len(env) // 2]) + env
    )
    done = b"\xfd" + struct.pack("<HHQ", 0, 0, 0)
    return _tds_packet(
        b"\xad" + struct.pack("<H", len(login_ack)) + login_ack
        + b"\xe3" + struct.pack("<H", len(env_change)) + env_change + done
    )


def _read_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("client disconnected")
        data.extend(chunk)
    return bytes(data)


class _TdsStub:
    def __init__(self):
        self._socket = socket.socket()
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self._socket.settimeout(0.2)
        self.port = self._socket.getsockname()[1]
        self._stopping = threading.Event()
        self._clients = []
        self._clients_lock = threading.Lock()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._stopping.set()
        self._socket.close()
        self._thread.join(timeout=1)
        with self._clients_lock:
            for client in self._clients:
                # close() alone does not end a connection that another thread
                # is reading from; shutdown() makes the peer see EOF.
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                client.close()

    def _serve(self):
        while not self._stopping.is_set():
            try:
                client, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._clients_lock:
                self._clients.append(client)
            threading.Thread(
                target=self._serve_client, args=(client,), daemon=True
            ).start()

    def _serve_client(self, client):
        client.settimeout(15)
        batches = 0
        try:
            while True:
                header = _read_exact(client, 8)
                packet_type = header[0]
                length = struct.unpack(">H", header[2:4])[0]
                body = _read_exact(client, length - 8)
                if packet_type == 0x12:
                    client.sendall(_prelogin_response())
                elif packet_type == 0x10:
                    self.login = body
                    client.sendall(_login_response(body[4:8]))
                elif packet_type == 0x01:
                    batches += 1
                    if batches == 1:
                        done = b"\xfd" + struct.pack("<HHQ", 0x0010, 0, 0)
                        client.sendall(_tds_packet(done))
                    # Leave the query batch unanswered to trigger its timeout.
        except (ConnectionError, OSError, TimeoutError):
            return


class _SilentServer:
    """Accepts TCP connections and never answers, to make the login time out."""

    def __init__(self):
        self._socket = socket.socket()
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self._socket.settimeout(0.2)
        self.port = self._socket.getsockname()[1]
        self.accepted = 0
        self._clients = []
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *args):
        # close() does not wake a thread blocked in accept(), so stop the loop
        # with an event and the accept timeout.
        self._stopping.set()
        self._socket.close()
        self._thread.join(timeout=1)
        for client in self._clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            client.close()

    def _serve(self):
        while not self._stopping.is_set():
            try:
                client, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self._clients.append(client)
            self.accepted += 1


def _run_query(connection, errors):
    try:
        connection.cursor().execute("SELECT 1")
    except Exception as exc:
        errors.append(exc)


def test_query_timeout_does_not_deadlock_other_connections():
    with _TdsStub() as server:
        connection = pymssql.connect(
            server="127.0.0.1",
            port=server.port,
            user="sa",
            password="test",
            login_timeout=5,
            timeout=1,
            autocommit=True,
        )
        query_errors = []
        query_thread = threading.Thread(
            target=_run_query, args=(connection, query_errors), daemon=True
        )
        query_thread.start()
        query_thread.join(timeout=5)

        second_connections = []
        connect_errors = []

        def reconnect():
            try:
                second_connections.append(
                    pymssql.connect(
                        server="127.0.0.1",
                        port=server.port,
                        user="sa",
                        password="test",
                        login_timeout=5,
                        timeout=1,
                        autocommit=True,
                    )
                )
            except Exception as exc:
                connect_errors.append(exc)

        connect_thread = threading.Thread(target=reconnect, daemon=True)
        connect_thread.start()
        connect_thread.join(timeout=5)

        try:
            assert not query_thread.is_alive(), "query timeout left the thread blocked"
            assert query_errors and isinstance(query_errors[0], pymssql.OperationalError)
            assert not connect_thread.is_alive(), "a later connect() was blocked"
            assert not connect_errors
            assert len(second_connections) == 1
        finally:
            if not query_thread.is_alive():
                connection.close()
            for second in second_connections:
                second.close()


def _stub_connect(server, timeout):
    return pymssql.connect(
        server="127.0.0.1",
        port=server.port,
        user="sa",
        password="test",
        login_timeout=5,
        timeout=timeout,
        autocommit=True,
    )


def _timed_query(connection):
    started = time.monotonic()
    with pytest.raises(pymssql.OperationalError):
        connection.cursor().execute("SELECT 1")
    return time.monotonic() - started


@pytest.mark.timeout(30, method="thread")
def test_query_timeout_when_server_stops_answering():
    """The query timeout also works when the server goes silent (#821)."""
    with _TdsStub() as server:
        connection = _stub_connect(server, timeout=1)
        try:
            assert _timed_query(connection) < 3
        finally:
            connection.close()


@pytest.mark.slow
@pytest.mark.timeout(60)
def test_query_timeout_is_per_connection():
    """Changing query_timeout on one connection leaves the others alone."""
    with _TdsStub() as server:
        conn_a = _stub_connect(server, timeout=4)
        conn_b = _stub_connect(server, timeout=4)
        try:
            conn_a._conn.query_timeout = 1
            assert conn_a._conn.query_timeout == 1
            assert conn_b._conn.query_timeout == 4

            elapsed_b = _timed_query(conn_b)
            assert elapsed_b >= 3, (
                "B timed out after %.1f s: A's query_timeout leaked into B" % elapsed_b)

            elapsed_a = _timed_query(conn_a)
            assert elapsed_a < 3, "A timed out after %.1f s, expected ~1 s" % elapsed_a
        finally:
            conn_a.close()
            conn_b.close()


@pytest.mark.slow
@pytest.mark.timeout(60)
def test_query_timeout_zero_clears_connection_timeout():
    """query_timeout = 0 after a positive value means "wait forever"."""
    with _TdsStub() as server:
        connection = _stub_connect(server, timeout=2)
        connection._conn.query_timeout = 0
        assert connection._conn.query_timeout == 0

        errors = []
        query_thread = threading.Thread(
            target=_run_query, args=(connection, errors), daemon=True
        )
        query_thread.start()
        query_thread.join(timeout=3.5)
        still_blocked = query_thread.is_alive()
    # Leaving the stub closes its sockets, which releases the blocked query.
    query_thread.join(timeout=10)
    try:
        assert still_blocked, "query timed out although query_timeout was cleared"
        assert not query_thread.is_alive()
    finally:
        if not query_thread.is_alive():
            connection.close()


@pytest.mark.timeout(30)
def test_query_timeout_rejects_negative_values():
    with _TdsStub() as server:
        connection = _stub_connect(server, timeout=0)
        try:
            with pytest.raises(ValueError):
                connection._conn.query_timeout = -1
            assert connection._conn.query_timeout == 0
        finally:
            connection.close()


def _timed_failed_login(**kwargs):
    """Connect to a silent server; return (elapsed seconds, connections accepted)."""
    with _SilentServer() as server:
        started = time.monotonic()
        with pytest.raises(pymssql.OperationalError):
            pymssql.connect(server="127.0.0.1", port=str(server.port), user="u",
                            password="p", **kwargs)
        elapsed = time.monotonic() - started
    log.debug("login with %r failed after %.2f s, %d connection(s) accepted",
              kwargs, elapsed, server.accepted)
    return elapsed, server.accepted


@pytest.mark.timeout(60)
def test_login_timeout_pinned_tds_version():
    """With an explicit tds_version the login gives up after login_timeout."""
    elapsed, accepted = _timed_failed_login(login_timeout=1, tds_version="7.4")
    # FreeTDS's deadline can fire a clock tick early as measured here: 0.99996 s
    # was seen on Windows ARM64.
    assert 0.9 <= elapsed < 2
    assert accepted == 1


@pytest.mark.timeout(60)
@pytest.mark.xfail(strict=False, reason="default tds_version retries the login: "
                                        "2 x login_timeout + about 5 s")
def test_login_timeout_default_tds_version():
    """Without tds_version the login should also give up after login_timeout."""
    elapsed, accepted = _timed_failed_login(login_timeout=1)
    assert 0.9 <= elapsed < 2
    assert accepted == 1
