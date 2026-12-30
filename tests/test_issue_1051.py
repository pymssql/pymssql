"""Text of a Sybase server that reports another character set than the stored one.

https://github.com/pymssql/pymssql/issues/1051

The server is a stub that speaks just enough TDS 5.0 for one query. Like Sybase, it does
not report its character set to a client that calls itself "DB-Library".
"""

import socket
import struct
import threading

import pytest

import pymssql

from .helpers import pymssqlconn

TEXT = "Костычева,17"
STORED = TEXT.encode("koi8-r")
QUERY = "SELECT name FROM table1"

DONE = b"\xfd" + struct.pack("<HHI", 0, 0, 0)
LOGIN, LOGIN7, PRELOGIN = 0x02, 0x10, 0x12


def reply(body):
    return struct.pack(">BBHHBB", 0x04, 0x01, len(body) + 8, 0, 0, 0) + body


def login_reply(login):
    name = b"stub"
    ack = b"\x05\x05\x00\x00\x00" + bytes([len(name)]) + name + b"\x0c\x05\x04\x00"
    body = b"\xad" + struct.pack("<H", len(ack)) + ack
    if b"DB-Library" not in login:
        env = b"\x03\x05iso_1\x00"
        body += b"\xe3" + struct.pack("<H", len(env)) + env
    return reply(body + DONE)


def rows_reply():
    # One column: name, status, user type, varchar(50), no locale.
    column = b"\x04name\x00" + struct.pack("<I", 2) + b"\x27\x32\x00"
    fmt = struct.pack("<H", 1) + column
    row = b"\xd1" + bytes([len(STORED)]) + STORED
    return reply(b"\xee" + struct.pack("<H", len(fmt)) + fmt + row
                 + b"\xfd" + struct.pack("<HHI", 0x10, 0, 1))


class SybaseStub:
    def __init__(self):
        self.queries = []
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port = self._socket.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self._socket.close()

    def _serve(self):
        while True:
            try:
                client, _ = self._socket.accept()
            except OSError:
                return
            try:
                with client, client.makefile("rb") as stream:
                    client.settimeout(15)
                    self._serve_client(client, stream)
            except OSError:
                continue

    def _serve_client(self, client, stream):
        message = b""
        while True:
            header = stream.read(8)
            # Like Sybase, disconnect a client that tries TDS 7 or later.
            if len(header) < 8 or header[0] in (LOGIN7, PRELOGIN):
                return
            message += stream.read(struct.unpack(">H", header[2:4])[0] - 8)
            if header[1] & 1:
                client.sendall(self._answer(header[0], message))
                message = b""

    def _answer(self, packet_type, message):
        if packet_type == LOGIN:
            return login_reply(message)
        self.queries.append(message)
        return rows_reply() if b"table1" in message else reply(DONE)


@pytest.fixture
def sybase(monkeypatch):
    monkeypatch.setenv("TDSVER", "5.0")
    stub = SybaseStub()
    yield stub
    stub.close()


def connect(stub, **kwargs):
    return pymssql.connect("127.0.0.1", "user", "password", port=str(stub.port),
                           charset="KOI8-R", conn_properties="", autocommit=True,
                           login_timeout=5, timeout=5, **kwargs)


def fetch(stub, query=QUERY, **kwargs):
    with connect(stub, **kwargs) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        return cursor.fetchall()


def test_text_is_decoded_with_charset(sybase):
    assert fetch(sybase, convert_charset=False) == [(TEXT,)]


def test_text_is_converted_by_default(sybase):
    """FreeTDS trusts the character set that the server reports."""
    assert fetch(sybase) == [(STORED.decode("latin-1"),)]


def test_query_is_sent_in_charset(sybase):
    query = f"{QUERY} WHERE name = '{TEXT}'"
    assert fetch(sybase, query, convert_charset=False) == [(TEXT,)]
    assert any(query.encode("koi8-r") in message for message in sybase.queries)


def test_detected_tds_version(sybase, monkeypatch):
    """FreeTDS tries TDS 7 first, then connects again with TDS 5.0."""
    monkeypatch.delenv("TDSVER")
    assert fetch(sybase, convert_charset=False) == [(TEXT,)]


@pytest.mark.parametrize("kwargs, charset", [
    ({}, "UTF-8"),
    ({"convert_charset": True}, "UTF-8"),
    ({"convert_charset": False}, "KOI8-R"),
])
def test_charset_attribute(sybase, kwargs, charset):
    with connect(sybase, **kwargs) as conn:
        assert conn._conn.charset == charset


@pytest.mark.mssql_server_required
def test_sql_server_without_conversion():
    """SQL Server gives the collation of each column, so its text is still right."""
    with pymssqlconn(charset="KOI8-R", convert_charset=False) as conn:
        cursor = conn.cursor()
        cursor.execute("CREATE TABLE #t (a varchar(40) COLLATE Cyrillic_General_CI_AS, "
                       "b nvarchar(40))")
        cursor.execute("INSERT INTO #t VALUES (%s, %s)", (TEXT, TEXT))
        cursor.execute("SELECT a, b FROM #t")
        assert cursor.fetchall() == [(TEXT, TEXT)]
